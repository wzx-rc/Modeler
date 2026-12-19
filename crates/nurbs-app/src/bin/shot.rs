#![allow(deprecated)]
//! forme-nurbs-shot: runs the real app headless (egui + wgpu, a software
//! GPU is fine) with the kernel process, plays scenarios with pointer
//! events and saves PNGs.
//!
//! cargo run --release -p nurbs-app --bin forme-nurbs-shot -- OUT_DIR [scenario prefix…]
//! (FORME_NURBS_KERNEL=path/to/forme-nurbs-kernel when it is not next to it)

use egui::{pos2, vec2, Event, Modifiers, PointerButton, Pos2, RawInput, Rect};
use glam::{DQuat, DVec3, Vec3};
use nurbs_app::draw::Drawer;
use nurbs_app::state::{AppState, PushKind, SelMode, Tool};
use nurbs_app::theme;
use nurbs_kernel::client::{kernel_exe, Kernel};
use nurbs_kernel::doc::PrimKind;
use nurbs_kernel::{Doc, EdgeRef, FaceTag, Op, Prim};
use std::time::{Duration, Instant};

const FMT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba8UnormSrgb;

struct Gpu {
    device: wgpu::Device,
    queue: wgpu::Queue,
}

impl Gpu {
    fn new() -> Gpu {
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor::new_without_display_handle_from_env());
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions { power_preference: wgpu::PowerPreference::HighPerformance, ..Default::default() })).expect("adapter");
        let i = adapter.get_info();
        eprintln!("GPU: {} ({:?})", i.name, i.backend);
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor { label: Some("shot"), required_limits: adapter.limits(), ..Default::default() })).expect("device");
        Gpu { device, queue }
    }

    fn target(&self, w: u32, h: u32) -> wgpu::Texture {
        self.device.create_texture(&wgpu::TextureDescriptor {
            label: Some("shot"),
            size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: FMT,
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::COPY_SRC,
            view_formats: &[],
        })
    }

    fn read_rgba(&self, tex: &wgpu::Texture) -> Vec<u8> {
        let (w, h) = (tex.width(), tex.height());
        let padded = (w * 4).div_ceil(wgpu::COPY_BYTES_PER_ROW_ALIGNMENT) * wgpu::COPY_BYTES_PER_ROW_ALIGNMENT;
        let buf = self.device.create_buffer(&wgpu::BufferDescriptor { label: Some("readback"), size: (padded * h) as u64, usage: wgpu::BufferUsages::COPY_DST | wgpu::BufferUsages::MAP_READ, mapped_at_creation: false });
        let mut enc = self.device.create_command_encoder(&Default::default());
        enc.copy_texture_to_buffer(
            wgpu::TexelCopyTextureInfo { texture: tex, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
            wgpu::TexelCopyBufferInfo { buffer: &buf, layout: wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(padded), rows_per_image: Some(h) } },
            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },
        );
        self.queue.submit([enc.finish()]);
        buf.map_async(wgpu::MapMode::Read, .., |r| r.expect("map"));
        let _ = self.device.poll(wgpu::PollType::wait_indefinitely());
        let data = buf.slice(..).get_mapped_range().expect("mapped");
        let mut out = Vec::with_capacity((w * h * 4) as usize);
        for row in 0..h {
            let s = (row * padded) as usize;
            out.extend_from_slice(&data[s..s + (w * 4) as usize]);
        }
        drop(data);
        buf.unmap();
        out
    }
}

struct Harness {
    gpu: Gpu,
    drawer: Drawer,
    ctx: egui::Context,
    st: AppState,
    t: f64,
    size: [f32; 2],
    ppp: f32,
    pending: Vec<Event>,
    out: String,
    mods: Modifiers,
    /// egui textures not drawn yet (applied with the next image).
    pending_tex: egui::TexturesDelta,
}

impl Harness {
    fn new(out: &str) -> Harness {
        let gpu = Gpu::new();
        let drawer = Drawer::new(&gpu.device, FMT);
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let st = AppState::new(Doc::default(), "Untitled", Kernel::start(None));
        // FORME_SHOT_SIZE="w,h" (points): another window size (a portrait screen)
        let size = std::env::var("FORME_SHOT_SIZE").ok().and_then(|v| {
            let p: Vec<f32> = v.split(',').filter_map(|x| x.trim().parse().ok()).collect();
            (p.len() == 2).then(|| [p[0], p[1]])
        }).unwrap_or([1600.0, 900.0]);
        Harness { gpu, drawer, ctx, st, t: 0.0, size, ppp: 2.0, pending: vec![], out: out.to_string(), mods: Modifiers::NONE, pending_tex: Default::default() }
    }

    /// A new app state on this document (its own kernel process).
    fn reset(&mut self, doc: Doc, name: &str) {
        let exe = kernel_exe();
        if exe.is_none() {
            eprintln!("kernel not found: set FORME_NURBS_KERNEL");
        }
        self.st = AppState::new(doc, name, Kernel::start(exe));
        // the change of tab drawn at once (scenario `tabanim` turns its
        // animation on), so the shots after a tab key do not catch it
        self.st.settings.tab_anim = false;
        // SDF objects drawn from their mesh, as before the raymarcher
        self.st.settings.sdf_raymarch = std::env::var("FORME_SDF_RAY").is_ok();
        // FORME_SDF_RAY_SCALE: the raymarch at 1:1, 1:2 (default) or 1:4
        self.st.settings.sdf_ray_scale = std::env::var("FORME_SDF_RAY_SCALE").ok().and_then(|v| v.parse().ok()).unwrap_or(2);
        self.ctx = egui::Context::default();
        theme::install(&self.ctx);
        self.pending_tex = Default::default();
        self.drawer = Drawer::new(&self.gpu.device, FMT);
        self.steps(2);
        self.settle();
        self.st.frame_all();
        self.steps(2);
        // the camera's flight ended (a scenario's own camera set next is
        // not taken back by it)
        self.settle();
    }

    fn raw(&mut self) -> RawInput {
        let mut raw = RawInput {
            // the window in points: smaller as the interface's size grows
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, egui::vec2(self.size[0], self.size[1]) / self.ctx.zoom_factor())),
            time: Some(self.t),
            predicted_dt: 1.0 / 60.0,
            events: std::mem::take(&mut self.pending),
            focused: true,
            ..Default::default()
        };
        raw.viewports.entry(egui::ViewportId::ROOT).or_default().native_pixels_per_point = Some(self.ppp);
        // iPad: the touches, as main.rs hands them over
        if self.st.touch.on {
            nurbs_app::touch::tick(&mut self.st, self.t);
            self.st.touch.apply(&mut raw);
        }
        raw
    }

    /// A touch (iPad), in screen points; `pencil`: the Apple Pencil.
    fn touch(&mut self, id: u64, phase: nurbs_app::touch::Phase, p: Pos2, pencil: bool) {
        nurbs_app::touch::on_touch(&self.ctx, &mut self.st, id, phase, p, pencil, self.t);
        self.step();
    }

    /// Touches moved together from `a` to `b` (one per start point).
    fn touch_drag(&mut self, a: &[(u64, Pos2)], b: &[Pos2], n: usize, release: bool) {
        use nurbs_app::touch::Phase;
        for (id, p) in a {
            nurbs_app::touch::on_touch(&self.ctx, &mut self.st, *id, Phase::Start, *p, false, self.t);
        }
        self.step();
        for i in 1..=n {
            let t = i as f32 / n as f32;
            for (k, (id, p)) in a.iter().enumerate() {
                nurbs_app::touch::on_touch(&self.ctx, &mut self.st, *id, Phase::Move, *p + (b[k] - *p) * t, false, self.t);
            }
            self.step();
        }
        if release {
            for (k, (id, _)) in a.iter().enumerate() {
                nurbs_app::touch::on_touch(&self.ctx, &mut self.st, *id, Phase::End, b[k], false, self.t);
            }
            self.steps(2);
        }
    }

    fn step(&mut self) {
        self.t += 1.0 / 60.0;
        // the Settings' Interface size, as main.rs applies it
        let want = self.st.settings.ui_scale.clamp(0.35, 1.75);
        if (self.ctx.zoom_factor() - want).abs() > 1e-4 {
            self.ctx.set_zoom_factor(want);
        }
        let raw = self.raw();
        self.st.tick(self.t);
        let st = &mut self.st;
        let out = self.ctx.run_pass(raw, |ctx| nurbs_app::run(ctx, st));
        // textures are applied with the next image
        self.pending_tex.append(out.textures_delta);
    }

    fn steps(&mut self, n: usize) {
        for _ in 0..n {
            self.step();
        }
    }

    /// Frames until the kernel has answered the latest document.
    fn settle(&mut self) {
        let end = Instant::now() + Duration::from_secs(20);
        while Instant::now() < end {
            self.step();
            if !self.st.building() && self.st.cam_anim.is_none() {
                self.steps(2);
                return;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        eprintln!("kernel: no answer in 20 s");
    }

    fn press(&mut self, p: Pos2, down: bool) {
        self.pending.push(Event::PointerMoved(p));
        self.pending.push(Event::PointerButton { pos: p, button: PointerButton::Primary, pressed: down, modifiers: self.mods });
        self.step();
    }

    /// The middle button.
    fn mpress(&mut self, p: Pos2, down: bool) {
        self.pending.push(Event::PointerMoved(p));
        self.pending.push(Event::PointerButton { pos: p, button: PointerButton::Middle, pressed: down, modifiers: self.mods });
        self.step();
    }

    /// Text typed (into the focused field).
    fn type_text(&mut self, t: &str) {
        self.pending.push(Event::Text(t.to_string()));
        self.step();
    }

    /// The right button (the marking menu).
    fn rpress(&mut self, p: Pos2, down: bool) {
        self.pending.push(Event::PointerMoved(p));
        self.pending.push(Event::PointerButton { pos: p, button: PointerButton::Secondary, pressed: down, modifiers: self.mods });
        self.step();
    }

    fn move_to(&mut self, p: Pos2) {
        self.pending.push(Event::PointerMoved(p));
        self.step();
    }

    /// Shift, Ctrl… held from now on.
    fn hold(&mut self, m: Modifiers) {
        self.mods = m;
        self.pending.push(Event::ModifiersChanged(m));
        self.step();
    }

    /// A key pressed (true) or let go (false), held in between.
    fn key_hold(&mut self, k: egui::Key, pressed: bool) {
        self.pending.push(Event::Key { key: k, physical_key: None, pressed, repeat: false, modifiers: self.mods });
        self.step();
    }

    /// The scenarios were written with the number row of before 5 Dec.
    /// (1 Object, 2 Vertex, 3 Edge, 4 Face; Ctrl + 2 to 4 convert): their
    /// keys are sent as the row is now (1 Vertex, 2 Edge, 3 Face, 4 Object),
    /// so each does what it did. `key_now` sends a key as it is.
    fn old_row(&self, k: egui::Key) -> egui::Key {
        use egui::Key::*;
        if self.mods.ctrl || self.mods.command {
            match k {
                Num2 => F9,
                Num3 => Num2,
                Num4 => Num3,
                o => o,
            }
        } else {
            match k {
                Num1 => Num4,
                Num2 => Num1,
                Num3 => Num2,
                Num4 => Num3,
                o => o,
            }
        }
    }

    fn key(&mut self, k: egui::Key) {
        let k = self.old_row(k);
        self.key_now(k);
    }

    fn key_now(&mut self, k: egui::Key) {
        for pressed in [true, false] {
            self.pending.push(Event::Key { key: k, physical_key: None, pressed, repeat: false, modifiers: self.mods });
            self.step();
        }
    }

    /// A key as winit gives it to egui on another layout: its physical
    /// place (`phys`), the logical key egui made of it (the physical one
    /// when the character has no egui key: AZERTY's & é "), the text typed.
    fn key_phys(&mut self, key: egui::Key, phys: egui::Key, text: &str) {
        let (key, phys) = if matches!(phys, egui::Key::Num1 | egui::Key::Num2 | egui::Key::Num3 | egui::Key::Num4) {
            let p = self.old_row(phys);
            (if key == phys { p } else { key }, p)
        } else {
            (key, phys)
        };
        self.pending.push(Event::Key { key, physical_key: Some(phys), pressed: true, repeat: false, modifiers: self.mods });
        self.pending.push(Event::Text(text.to_string()));
        self.step();
        self.pending.push(Event::Key { key, physical_key: Some(phys), pressed: false, repeat: false, modifiers: self.mods });
        self.step();
    }

    fn click(&mut self, p: Pos2) {
        self.press(p, true);
        self.press(p, false);
        self.steps(2);
    }

    fn drag(&mut self, a: Pos2, b: Pos2, n: usize, release: bool) {
        self.press(a, true);
        for i in 1..=n {
            let t = i as f32 / n as f32;
            self.move_to(a + (b - a) * t);
        }
        if release {
            self.press(b, false);
            self.step();
        }
    }

    /// One frame as the app makes it, drawn but not read back: the time of
    /// the tick (the kernel's answers taken), of the interface and of the
    /// drawing (ms). `perf` uses it.
    fn frame_timed(&mut self) -> [f64; 3] {
        self.t += 1.0 / 60.0;
        let raw = self.raw();
        let t0 = Instant::now();
        self.st.tick(self.t);
        let t1 = Instant::now();
        let st = &mut self.st;
        let mut out = self.ctx.run_pass(raw, |ctx| nurbs_app::run(ctx, st));
        let t2 = Instant::now();
        let paint = self.ctx.tessellate(std::mem::take(&mut out.shapes), out.pixels_per_point);
        let mut tex = std::mem::take(&mut self.pending_tex);
        tex.append(out.textures_delta);
        let (w, h) = ((self.size[0] * self.ppp) as u32, (self.size[1] * self.ppp) as u32);
        let target = self.gpu.target(w, h);
        let view = target.create_view(&Default::default());
        self.drawer.render(&self.gpu.device, &self.gpu.queue, &view, [w, h], out.pixels_per_point, &self.st, &paint, &mut tex);
        let t3 = Instant::now();
        [(t1 - t0).as_secs_f64() * 1e3, (t2 - t1).as_secs_f64() * 1e3, (t3 - t2).as_secs_f64() * 1e3]
    }

    /// One image drawn and the GPU waited for: its time in ms.
    fn gpu_frame(&mut self) -> f64 {
        self.t += 1.0 / 60.0;
        let raw = self.raw();
        self.st.tick(self.t);
        let st = &mut self.st;
        let mut out = self.ctx.run_pass(raw, |ctx| nurbs_app::run(ctx, st));
        let paint = self.ctx.tessellate(std::mem::take(&mut out.shapes), out.pixels_per_point);
        let mut tex = std::mem::take(&mut self.pending_tex);
        tex.append(out.textures_delta);
        let (w, h) = ((self.size[0] * self.ppp) as u32, (self.size[1] * self.ppp) as u32);
        let target = self.gpu.target(w, h);
        let view = target.create_view(&Default::default());
        let _ = self.gpu.device.poll(wgpu::PollType::wait_indefinitely());
        let t0 = Instant::now();
        self.drawer.render(&self.gpu.device, &self.gpu.queue, &view, [w, h], out.pixels_per_point, &self.st, &paint, &mut tex);
        let _ = self.gpu.device.poll(wgpu::PollType::wait_indefinitely());
        t0.elapsed().as_secs_f64() * 1e3
    }

    fn screen_of(&self, w: Vec3) -> Pos2 {
        let p = self.st.view().project(w).expect("in front");
        pos2(p[0], p[1])
    }

    fn shot(&mut self, name: &str) {
        self.t += 1.0 / 60.0;
        let raw = self.raw();
        self.st.tick(self.t);
        let st = &mut self.st;
        let mut out = self.ctx.run_pass(raw, |ctx| nurbs_app::run(ctx, st));
        let paint = self.ctx.tessellate(std::mem::take(&mut out.shapes), out.pixels_per_point);
        let mut tex = std::mem::take(&mut self.pending_tex);
        tex.append(out.textures_delta);
        let (w, h) = ((self.size[0] * self.ppp) as u32, (self.size[1] * self.ppp) as u32);
        let target = self.gpu.target(w, h);
        let view = target.create_view(&Default::default());
        self.drawer.render(&self.gpu.device, &self.gpu.queue, &view, [w, h], out.pixels_per_point, &self.st, &paint, &mut tex);
        let px = self.gpu.read_rgba(&target);
        let path = format!("{}/{}.png", self.out, name);
        if let Some(dir) = std::path::Path::new(&path).parent() {
            std::fs::create_dir_all(dir).ok();
        }
        image::save_buffer(&path, &px, w, h, image::ExtendedColorType::Rgba8).expect("png");
        let m = self.st.model.as_ref();
        eprintln!("{path}  ({} faces, {} edges, errors {:?})", m.map(|m| m.faces.len()).unwrap_or(0), m.map(|m| m.edges.len()).unwrap_or(0), m.map(|m| m.errors.clone()).unwrap_or_default());
    }
}

/// The test part: a 40 mm block, a hole through it, a boss on top, a slot.
fn test_part() -> Doc {
    let mut d = Doc::default();
    let block = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
    d.feature_mut(block).unwrap().name = "Block".into();
    let hole = d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, DVec3::new(-10.0, -5.0, 0.0), DQuat::IDENTITY);
    d.feature_mut(hole).unwrap().name = "Hole".into();
    let boss = d.add(Op::Add, Prim::Cylinder { radius: 7.0, height: 10.0 }, DVec3::new(10.0, 20.0, 0.0), DQuat::IDENTITY);
    d.feature_mut(boss).unwrap().name = "Boss".into();
    let slot = d.add(Op::Carve, Prim::Box { x: 8.0, y: 8.0, z: 40.0 }, DVec3::new(0.0, 14.0, 0.0), DQuat::IDENTITY);
    d.feature_mut(slot).unwrap().name = "Slot".into();
    d
}

/// `--serve [mesh.obj]`: the app headless, its link with Claude open
/// (`remote.rs`, port FORME_NURBS_PORT or 47830), until killed: the MCP
/// server `forme-nurbs-mcp` can drive it (tests without a screen).
fn serve(mesh: Option<&str>) {
    let mut h = Harness::new("/tmp");
    h.reset(Doc::default(), "Untitled");
    if let Some(m) = mesh {
        h.st.import_reference(m);
    }
    match nurbs_app::remote::start(&mut h.st, std::sync::Arc::new(|| {})) {
        Ok(p) => eprintln!("serving on 127.0.0.1:{p}"),
        Err(e) => {
            eprintln!("no link: {e}");
            return;
        }
    }
    loop {
        h.step();
        nurbs_app::remote::poll(&mut h.st);
        if !h.st.link.captures.is_empty() {
            let (gpu, drawer) = (&h.gpu, &mut h.drawer);
            nurbs_app::remote::render_captures(&mut h.st, |st, w, hh| {
                let tex = gpu.target(w, hh);
                let view = tex.create_view(&Default::default());
                drawer.render(&gpu.device, &gpu.queue, &view, [w, hh], 1.0, st, &[], &mut egui::TexturesDelta::default());
                gpu.read_rgba(&tex)
            });
        }
        std::thread::sleep(Duration::from_millis(8));
    }
}

/// A shape added and named (the `object` scenario).
fn named(d: &mut Doc, op: Op, prim: Prim, origin: DVec3, rot: DQuat, name: &str) -> u32 {
    let id = d.add(op, prim, origin, rot);
    d.feature_mut(id).unwrap().name = name.into();
    id
}

/// The model's edges between a face of `a` and a face of `b` (feature,
/// sub), as a click would name them (`object`).
fn edges_between(h: &Harness, a: (u32, u16), b: (u32, u16)) -> Vec<EdgeRef> {
    let Some(m) = h.st.model.as_ref() else { return vec![] };
    let tag = |i: i32| m.faces.get(i as usize).and_then(|f| f.tag);
    let (ta, tb) = (FaceTag { feature: a.0, sub: a.1 }, FaceTag { feature: b.0, sub: b.1 });
    let mut out = vec![];
    for e in &m.edges {
        let (x, y) = (tag(e.faces[0]), tag(e.faces[1]));
        let hit = (x == Some(ta) && y == Some(tb)) || (x == Some(tb) && y == Some(ta));
        if hit && !e.pts.is_empty() {
            let p = e.pts[e.pts.len() / 2];
            out.push(EdgeRef { faces: [ta.pack(), tb.pack()], at: DVec3::new(p[0] as f64, p[1] as f64, p[2] as f64) });
        }
    }
    out
}

/// One modelling step as the app makes it (one edit, one undo step),
/// timed until the fine model is shown (`object`).
fn timed<T: Default>(h: &mut Harness, log: &mut Vec<String>, label: &str, f: impl FnOnce(&mut Doc) -> T) -> T {
    let mut r = T::default();
    let t0 = Instant::now();
    h.st.edit(label, |d| r = f(d));
    h.settle();
    let wall = t0.elapsed().as_secs_f64() * 1e3;
    let m = h.st.model.as_ref();
    let errs = m.map(|m| m.errors.clone()).unwrap_or_default();
    let line = format!("{:<34} {:>6.0} ms  kernel {:>6.0} ms  {:>3} features  {:>4} faces  {:>6} triangles  {} errors {}", label, wall, m.map_or(0.0, |m| m.ms), h.st.doc.features.len(), m.map_or(0, |m| m.faces.len()), m.map_or(0, |m| m.triangles.len()), errs.len(), if errs.is_empty() { String::new() } else { format!("{errs:?}") });
    eprintln!("  {line}");
    log.push(line);
    r
}

/// A Library sample made on a plate (60 × 10 × 60, its top at y = 10),
/// then saved from its shapes (`library`).
fn make_sample(h: &mut Harness, name: &str, f: impl FnOnce(&mut Harness, u32) -> Vec<u32>) {
    let mut log = vec![];
    h.reset(Doc::default(), name);
    let plate = timed(h, &mut log, "Plate", |d| named(d, Op::Add, Prim::Box { x: 60.0, y: 10.0, z: 60.0 }, DVec3::ZERO, DQuat::IDENTITY, "Plate"));
    let ids = f(h, plate);
    h.st.sel_mode = SelMode::Object;
    h.st.selection = ids;
    h.settle();
    let errs = h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
    let i = h.st.save_sample(Some(name));
    let s = i.and_then(|i| h.st.library.samples.get(i));
    eprintln!("  sample {name}: {:?} features, {} triangles, {} edges, errors {errs:?}", s.map(|s| s.counts()), s.map_or(0, |s| s.tris.len()), s.map_or(0, |s| s.edges.len()));
}

/// `library` (Romain 24 nov., 8 h 21: "un nouveau composant la Library…
/// sauvegarder de petits samples et ensuite les placer en interactif sur
/// les surfaces comme des boulons"): four samples made on a plate and
/// saved (a socket bolt, a domed rivet, a vent whose rim fillet names the
/// plate, a boss with its foot fillet and its hole), the Library island,
/// then each placed with clicks on a part's faces: on a hole's centre, on
/// a slanted face, on a side, on a round face, turned with ].
fn library(h: &mut Harness, out: &str) {
    let docs = format!("{out}/docs");
    let _ = std::fs::remove_dir_all(format!("{docs}/library"));
    std::env::set_var("FORME_DOCS", &docs);
    let up = DQuat::IDENTITY;
    let mut log: Vec<String> = vec![];
    make_sample(h, "Socket bolt", |h, plate| {
        let mut log = vec![];
        let head = timed(h, &mut log, "Head", |d| named(d, Op::Add, Prim::Cylinder { radius: 4.0, height: 3.0 }, DVec3::new(0.0, 10.0, 0.0), up, "Head"));
        let hex: Vec<[f64; 2]> = (0..6).map(|k| { let a = std::f64::consts::TAU * k as f64 / 6.0; [0.5 * a.cos(), 0.5 * a.sin() / 0.866] }).collect();
        let sock = timed(h, &mut log, "Socket", |d| {
            let id = named(d, Op::Carve, Prim::Profile { x: 3.4, y: 1.8, z: 2.94 }, DVec3::new(0.0, 11.3, 0.0), up, "Socket");
            d.feature_mut(id).unwrap().profile = Some(nurbs_kernel::doc::Profile { points: hex, smooth: vec![false; 6], corner: vec![0.0; 6], tension: vec![], open: false, spline: false });
            id
        });
        let e = edges_between(h, (head, 0), (head, 1));
        timed(h, &mut log, "Head fillet 0.6", |d| d.add_round(0.6, false, e));
        let _ = plate;
        vec![head, sock]
    });
    make_sample(h, "Rivet", |h, _| {
        let mut log = vec![];
        let r = timed(h, &mut log, "Rivet", |d| named(d, Op::Add, Prim::Cylinder { radius: 2.5, height: 1.4 }, DVec3::new(0.0, 10.0, 0.0), up, "Rivet"));
        let e = edges_between(h, (r, 0), (r, 1));
        timed(h, &mut log, "Dome", |d| d.add_round(1.2, false, e));
        vec![r]
    });
    make_sample(h, "Vent", |h, plate| {
        let mut log = vec![];
        let v = timed(h, &mut log, "Vent", |d| {
            let id = named(d, Op::Carve, Prim::Profile { x: 14.0, y: 1.6, z: 4.0 }, DVec3::new(0.0, 8.5, 0.0), up, "Vent");
            d.feature_mut(id).unwrap().profile = Some(nurbs_kernel::doc::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], smooth: vec![false; 4], corner: vec![2.0; 4], tension: vec![], open: false, spline: false });
            id
        });
        let mut e = vec![];
        for sub in 3..20 {
            e.extend(edges_between(h, (v, sub), (plate, 2)));
        }
        eprintln!("  vent rim edges: {}", e.len());
        timed(h, &mut log, "Vent rim 0.4", |d| d.add_round(0.4, false, e));
        vec![v]
    });
    make_sample(h, "Boss", |h, plate| {
        let mut log = vec![];
        let b = timed(h, &mut log, "Boss", |d| named(d, Op::Add, Prim::Cylinder { radius: 5.0, height: 4.0 }, DVec3::new(0.0, 10.0, 0.0), up, "Boss"));
        let hole = timed(h, &mut log, "Hole", |d| named(d, Op::Carve, Prim::Cylinder { radius: 2.0, height: 5.0 }, DVec3::new(0.0, 9.1, 0.0), up, "Hole"));
        let e = edges_between(h, (b, 0), (plate, 2));
        timed(h, &mut log, "Foot fillet 1", |d| d.add_round(1.0, false, e));
        let e = edges_between(h, (b, 0), (b, 1));
        timed(h, &mut log, "Top chamfer 0.5", |d| d.add_round(0.5, true, e));
        vec![b, hole]
    });
    let _ = &mut log;
    h.shot("zero-library-1-boss-sample");
    // the samples written: those of the app are these (assets/library)
    let lib = format!("{docs}/library");
    let names: Vec<String> = std::fs::read_dir(&lib).map(|r| r.flatten().map(|e| e.file_name().to_string_lossy().to_string()).collect()).unwrap_or_default();
    eprintln!("  library files: {names:?}");
    // the same four come with the app: the copies saved here put aside
    // (FORME_KEEP_LIBRARY=1 keeps them, to copy into assets/library)
    if std::env::var("FORME_KEEP_LIBRARY").is_err() {
        let _ = std::fs::remove_dir_all(&lib);
    }
    // a part to put them on: a plate with a hole, a slanted block, a pipe
    let mut d = Doc::default();
    let plate = named(&mut d, Op::Add, Prim::Box { x: 120.0, y: 8.0, z: 70.0 }, DVec3::ZERO, up, "Plate");
    let hole = named(&mut d, Op::Carve, Prim::Cylinder { radius: 3.0, height: 12.0 }, DVec3::new(-35.0, -2.0, 18.0), up, "Hole");
    let wedge = named(&mut d, Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 40.0 }, DVec3::new(30.0, 8.0, 0.0), DQuat::from_rotation_z(0.35), "Wedge");
    let pipe = named(&mut d, Op::Add, Prim::Cylinder { radius: 10.0, height: 60.0 }, DVec3::new(-55.0, 18.0, -22.0), DQuat::from_rotation_z(-std::f64::consts::FRAC_PI_2), "Pipe");
    let _ = (plate, hole, wedge, pipe);
    h.reset(d, "Library");
    h.st.library.load();
    h.st.library.open = true;
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.55;
    h.st.frame_all();
    h.settle();
    let idx = |h: &Harness, n: &str| h.st.library.samples.iter().position(|s| s.name == n && !s.builtin()).or_else(|| h.st.library.samples.iter().position(|s| s.name == n)).unwrap_or(0);
    eprintln!("  samples: {:?}", h.st.library.samples.iter().map(|s| (s.name.clone(), s.builtin(), s.counts())).collect::<Vec<_>>());
    h.shot("zero-library-2-island");
    // the bolt on the hole's centre (it catches), then turned and put on the plate
    let i = idx(h, "Socket bolt");
    h.st.arm_place(i);
    let at = h.screen_of(Vec3::new(-35.0, 8.0, 18.0) + Vec3::new(1.2, 0.0, 0.8));
    h.move_to(at);
    h.steps(3);
    eprintln!("  spot on the hole: {:?}", h.st.place.as_ref().and_then(|p| p.spot).map(|s| (s.p, s.snapped)));
    h.shot("zero-library-3-preview-on-hole");
    h.click(at);
    h.settle();
    for x in [-50.0, -20.0] {
        let at = h.screen_of(Vec3::new(x, 8.0, 28.0));
        h.move_to(at);
        h.steps(2);
        h.key(egui::Key::CloseBracket);
        h.key(egui::Key::CloseBracket);
        h.click(at);
        h.settle();
    }
    // the boss on the slanted top: its normal is the boss's up
    h.st.arm_place(idx(h, "Boss"));
    let top = Vec3::new(30.0, 8.0, 0.0) + (glam::Quat::from_rotation_z(0.35) * Vec3::new(0.0, 20.0, 0.0));
    let at = h.screen_of(top + Vec3::new(0.0, 0.0, -8.0));
    h.move_to(at);
    h.steps(3);
    h.shot("zero-library-4-preview-slanted");
    h.click(at);
    h.settle();
    // vents in a row on the plate, rivets along the pipe
    h.st.arm_place(idx(h, "Vent"));
    for z in [-8.0, 2.0, 12.0] {
        let at = h.screen_of(Vec3::new(-10.0, 8.0, z + 10.0));
        h.move_to(at);
        h.steps(2);
        h.click(at);
        h.settle();
    }
    h.st.arm_place(idx(h, "Rivet"));
    for x in [-48.0, -36.0, -24.0, -12.0] {
        let at = h.screen_of(Vec3::new(x, 18.0 + 10.0 * 0.6, -22.0 + 10.0 * 0.8));
        h.move_to(at);
        h.steps(2);
        h.click(at);
        h.settle();
    }
    h.st.select_tool();
    h.settle();
    let m = h.st.model.as_ref();
    eprintln!("  placed: {} features, {} objects, errors {:?}", h.st.doc.features.len(), h.st.doc.objects.len(), m.map(|m| m.errors.clone()));
    eprintln!("  objects: {:?}", h.st.doc.objects.iter().map(|o| (o.name.clone(), o.members.len())).collect::<Vec<_>>());
    if let Some(m) = h.st.model.as_ref() {
        for f in h.st.doc.features.iter().filter(|f| f.round.is_some()) {
            for e in &f.round.as_ref().unwrap().edges {
                let (a, b) = (FaceTag::unpack(e.faces[0]), FaceTag::unpack(e.faces[1]));
                let n = m.edges.iter().filter(|me| { let t = |i: i32| m.faces.get(i as usize).and_then(|x| x.tag); let (x, y) = (t(me.faces[0]), t(me.faces[1])); (x == a && y == b) || (x == b && y == a) }).count();
                eprintln!("  {} edge {:?}/{:?} at {:?}: {n} in the model", f.name, a, b, e.at);
            }
        }
    }
    h.shot("zero-library-5-placed");
    h.st.camera.yaw = -0.4;
    h.st.camera.pitch = 0.35;
    h.st.camera.dist *= 0.6;
    h.settle();
    h.shot("zero-library-6-close");
    // a placed boss selected: its operations with it, as any shape
    let boss = h.st.doc.features.iter().rev().find(|f| f.name.starts_with("Boss")).map(|f| f.id);
    if let Some(b) = boss {
        h.st.selection = vec![b];
        h.settle();
        h.shot("zero-library-7-boss-selected");
    }
}

/// `cable` (Romain 24 nov., 8 h 21: "un premier système de Câble"): two
/// blocks, each with a connector boss; the Cable tool (H) clicks on the
/// first boss's centre, a point on the ground between them, the second
/// boss's centre, then Enter; its slack and diameter changed in its window.
fn cable(h: &mut Harness) {
    let up = DQuat::IDENTITY;
    let mut d = Doc::default();
    named(&mut d, Op::Add, Prim::Box { x: 50.0, y: 30.0, z: 40.0 }, DVec3::new(-50.0, 0.0, 0.0), up, "Box A");
    named(&mut d, Op::Add, Prim::Cylinder { radius: 5.0, height: 4.0 }, DVec3::new(-40.0, 30.0, 0.0), up, "Plug A");
    named(&mut d, Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 40.0 }, DVec3::new(60.0, 0.0, 10.0), up, "Box B");
    named(&mut d, Op::Add, Prim::Cylinder { radius: 5.0, height: 4.0 }, DVec3::new(60.0, 10.0, 30.0), DQuat::from_rotation_x(std::f64::consts::FRAC_PI_2), "Plug B");
    h.reset(d, "Cable");
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.45;
    h.st.frame_all();
    h.settle();
    h.key(egui::Key::H);
    eprintln!("  tool {:?}", h.st.tool);
    let pts = [Vec3::new(-40.0, 34.0, 0.0), Vec3::new(0.0, 0.0, 35.0), Vec3::new(60.0, 10.0, 34.0)];
    for (k, w) in pts.iter().enumerate() {
        let at = h.screen_of(*w);
        h.move_to(at);
        h.steps(2);
        h.click(at);
        h.steps(30);
        eprintln!("  point {k}: {:?}", h.st.cable_draw.as_ref().and_then(|c| c.last().copied()));
    }
    let hover = h.screen_of(Vec3::new(25.0, 0.0, 45.0));
    h.move_to(hover);
    h.steps(2);
    h.shot("zero-cable-1-drawing");
    h.move_to(h.screen_of(Vec3::new(60.0, 10.0, 34.0)));
    h.steps(2);
    h.key(egui::Key::Enter);
    h.settle();
    let id = h.st.selection.first().copied();
    let m = h.st.model.as_ref();
    eprintln!("  cable {:?}: objects {:?}, errors {:?}", id, h.st.doc.objects.iter().map(|o| (o.name.clone(), o.members.clone())).collect::<Vec<_>>(), m.map(|m| m.errors.clone()));
    h.st.select_tool();
    h.st.selection = id.into_iter().collect();
    h.settle();
    h.shot("zero-cable-2-made");
    if let Some(id) = id {
        h.st.set_cable(id, None, Some(0.15), false);
        h.settle();
        h.shot("zero-cable-3-slack");
        h.st.set_cable(id, Some(3.0), None, false);
        h.settle();
        eprintln!("  thicker: errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        h.st.camera.yaw = 1.2;
        h.st.camera.pitch = 0.25;
        h.settle();
        h.shot("zero-cable-4-thicker");
    }
}

/// Groups of groups (19 Dec., the list of 18 Dec.): two blocks grouped,
/// that group and a post grouped again (Ctrl + G), a click takes the whole
/// outer group; opened, a click takes the inner group, moved alone; closed,
/// all moved (both pivots follow); the outer group ungrouped, Ctrl + Z.
fn nested_groups(h: &mut Harness) {
    let mut d = Doc::default();
    let a = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::new(-30.0, 0.0, 0.0), DQuat::IDENTITY);
    let b = d.add(Op::Add, Prim::Box { x: 20.0, y: 12.0, z: 20.0 }, DVec3::new(0.0, 0.0, 0.0), DQuat::IDENTITY);
    let c = d.add(Op::Add, Prim::Cylinder { radius: 8.0, height: 30.0 }, DVec3::new(32.0, 0.0, 0.0), DQuat::IDENTITY);
    let e = d.add(Op::Add, Prim::Box { x: 14.0, y: 14.0, z: 14.0 }, DVec3::new(0.0, 0.0, 40.0), DQuat::IDENTITY);
    h.reset(d, "Nested groups");
    h.st.camera.frame(Vec3::new(-50.0, 0.0, -20.0), Vec3::new(50.0, 35.0, 55.0));
    h.steps(2);
    h.settle();
    h.key(egui::Key::F8);
    let say = |h: &Harness, what: &str| {
        eprintln!("  {what}: selection {:?}, selected group {:?}", h.st.selection, h.st.selected_group().map(|g| g.name.clone()));
        for g in &h.st.doc.groups {
            eprintln!("    {} {:?} parent {:?} at ({:.1} {:.1} {:.1}) {}", g.name, g.members, g.parent.and_then(|p| h.st.doc.group(p)).map(|p| p.name.clone()), g.origin.x, g.origin.y, g.origin.z, if g.open { "open" } else { "closed" });
        }
        if let Some(t) = h.st.toast.as_ref() {
            eprintln!("    toast: {}", t.text);
        }
    };
    let top = |h: &Harness, id: u32| {
        let f = h.st.doc.feature(id).unwrap();
        h.screen_of((f.origin + f.axis() * f.prim.height()).as_vec3())
    };
    let at = |h: &Harness, id: u32| h.st.doc.feature(id).map(|f| format!("({:.1} {:.1} {:.1})", f.origin.x, f.origin.y, f.origin.z)).unwrap_or_default();
    let ctrl_g = |h: &mut Harness, shift: bool| {
        h.hold(if shift { Modifiers::CTRL | Modifiers::SHIFT } else { Modifiers::CTRL });
        h.key(egui::Key::G);
        h.hold(Modifiers::NONE);
        h.settle();
    };
    // the two blocks grouped
    h.click(top(h, a));
    h.hold(Modifiers::SHIFT);
    h.click(top(h, b));
    h.hold(Modifiers::NONE);
    ctrl_g(h, false);
    say(h, "two blocks grouped");
    // a click on a block takes that group; Shift + click the post; Ctrl + G
    h.key(egui::Key::Escape);
    h.steps(2);
    h.click(top(h, a));
    h.hold(Modifiers::SHIFT);
    h.click(top(h, c));
    h.hold(Modifiers::NONE);
    h.settle();
    say(h, "the group and the post picked");
    ctrl_g(h, false);
    say(h, "grouped again");
    let outer = h.st.selected_group().map(|g| g.id).expect("the outer group selected");
    let inner = h.st.doc.child_groups(Some(outer)).first().map(|g| g.id).expect("a group inside");
    h.shot("nested-groups-1-grouped");
    // a click on a block: the whole outer group
    h.key(egui::Key::Escape);
    h.steps(2);
    h.click(top(h, b));
    h.settle();
    say(h, "a block clicked (outer closed)");
    h.shot("nested-groups-2-outer");
    // the outer group opened: a click on a block takes the inner group
    h.st.set_group_open(outer, true);
    h.key(egui::Key::Escape);
    h.steps(2);
    // (the other block: a second click on the same one so soon is a
    // double-click, which enters its Object)
    h.click(top(h, a));
    h.settle();
    say(h, "a block clicked (outer open)");
    let in_at = h.st.doc.group(inner).unwrap().origin;
    let out_at = h.st.doc.group(outer).unwrap().origin;
    h.key(egui::Key::W);
    h.settle();
    let hot = user_arrow(h, Vec3::Z, -15.0);
    h.settle();
    say(h, "the inner group moved 15 along -Z");
    eprintln!("    arrow grabbed {hot} | a {} b {} c {} | inner pivot moved {:.1}, outer {:.1}", at(h, a), at(h, b), at(h, c), h.st.doc.group(inner).unwrap().origin.distance(in_at), h.st.doc.group(outer).unwrap().origin.distance(out_at));
    h.shot("nested-groups-3-inner-moved");
    // closed again: a click on the post takes all; moved up 10
    h.st.set_group_open(outer, false);
    h.key(egui::Key::Escape);
    h.steps(2);
    h.click(top(h, c));
    h.settle();
    say(h, "the post clicked (outer closed again)");
    let in_at = h.st.doc.group(inner).unwrap().origin;
    let out_at = h.st.doc.group(outer).unwrap().origin;
    user_arrow(h, Vec3::X, 12.0);
    h.settle();
    eprintln!("    all moved 12 along X: a {} b {} c {} e {} | inner pivot moved {:.1}, outer {:.1}", at(h, a), at(h, b), at(h, c), at(h, e), h.st.doc.group(inner).unwrap().origin.distance(in_at), h.st.doc.group(outer).unwrap().origin.distance(out_at));
    h.shot("nested-groups-4-all-moved");
    // Ctrl + D: the outer group copied with the inner one
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::D);
    h.hold(Modifiers::NONE);
    h.settle();
    say(h, "Ctrl + D");
    h.shot("nested-groups-5-copied");
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::Z);
    h.hold(Modifiers::NONE);
    h.settle();
    // the outer group ungrouped: the inner one stays, at the top
    h.st.select_group(outer, false);
    ctrl_g(h, true);
    say(h, "the outer group ungrouped");
    h.shot("nested-groups-6-ungrouped");
    for _ in 0..3 {
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        if h.st.doc.group(outer).is_some() {
            break;
        }
    }
    say(h, "Ctrl + Z");
    let back = Doc::from_json(&h.st.doc.to_json()).unwrap();
    eprintln!("    written and read again: groups the same {}", back.groups == h.st.doc.groups);
}

/// `cable-edit` (the list of 18 Dec.: a cable's points edited after it is
/// made): a cable between two plugs made by the tool, then in Vertex mode
/// its middle point picked by a click and raised by the gizmo's arrow, a
/// point inserted after it, an end point moved along X, a point deleted,
/// the last two refused, Ctrl + Z / Y.
fn cable_edit(h: &mut Harness) {
    let up = DQuat::IDENTITY;
    let mut d = Doc::default();
    named(&mut d, Op::Add, Prim::Box { x: 50.0, y: 30.0, z: 40.0 }, DVec3::new(-50.0, 0.0, 0.0), up, "Box A");
    named(&mut d, Op::Add, Prim::Cylinder { radius: 5.0, height: 4.0 }, DVec3::new(-40.0, 30.0, 0.0), up, "Plug A");
    named(&mut d, Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 40.0 }, DVec3::new(60.0, 0.0, 10.0), up, "Box B");
    named(&mut d, Op::Add, Prim::Cylinder { radius: 5.0, height: 4.0 }, DVec3::new(60.0, 10.0, 30.0), DQuat::from_rotation_x(std::f64::consts::FRAC_PI_2), "Plug B");
    h.reset(d, "Cable edit");
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.45;
    h.st.frame_all();
    h.settle();
    h.key(egui::Key::H);
    for w in [Vec3::new(-40.0, 34.0, 0.0), Vec3::new(0.0, 0.0, 35.0), Vec3::new(60.0, 10.0, 34.0)] {
        let at = h.screen_of(w);
        h.move_to(at);
        h.steps(2);
        h.click(at);
        h.steps(30);
    }
    h.key(egui::Key::Enter);
    h.settle();
    let Some(id) = h.st.selection.first().copied() else {
        eprintln!("  !! no cable made");
        return;
    };
    let pts = |h: &Harness| h.st.doc.feature(id).map(|f| f.cable_points().iter().map(|q| format!("({:.1}, {:.1}, {:.1})", q.x, q.y, q.z)).collect::<Vec<_>>().join(" ")).unwrap_or_default();
    let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
    eprintln!("  made: {} | errors {:?}", pts(h), errs(h));
    h.key(egui::Key::Q);
    h.key(egui::Key::Escape);
    h.st.selection.clear();
    // Vertex mode (the harness's old number row: 2)
    h.key(egui::Key::Num2);
    h.key(egui::Key::W);
    h.settle();
    eprintln!("  Vertex mode: {} vertices seen, cable points among them {}", h.st.visible_vertices().len(), h.st.cable_vertices().iter().filter(|c| h.st.visible_vertices().iter().any(|v| v.0.distance(c.1) < 1e-3)).count());
    h.shot("zero-cable-edit-1-points");
    // the middle point clicked, raised 15 mm by the Y arrow
    let mid = h.st.doc.feature(id).unwrap().cable_points()[1];
    let at = h.screen_of(mid.as_vec3());
    h.move_to(at);
    h.steps(2);
    h.click(at);
    h.steps(3);
    eprintln!("  picked {:?} cable points {:?}", h.st.vert_sel.len(), h.st.picked_cable_points());
    h.shot("zero-cable-edit-2-picked");
    let hot = user_arrow(h, Vec3::Y, 15.0);
    h.settle();
    eprintln!("  raised (arrow hot {hot}): {} | errors {:?} | undo {:?}", pts(h), errs(h), h.st.undo_labels().last());
    h.shot("zero-cable-edit-3-raised");
    // a point inserted after it (the card's button)
    if let Some(p) = h.st.picked_cable_points() {
        h.st.insert_cable_points(&p);
    }
    h.settle();
    eprintln!("  inserted: {} | picked {} | errors {:?}", pts(h), h.st.vert_sel.len(), errs(h));
    h.shot("zero-cable-edit-4-inserted");
    // the new point moved out along Z
    let hot = user_arrow(h, Vec3::Z, 12.0);
    h.settle();
    eprintln!("  new point out (arrow hot {hot}): {} | errors {:?}", pts(h), errs(h));
    h.shot("zero-cable-edit-5-out");
    // the first point deleted, then the last two refused
    let first = h.st.doc.feature(id).unwrap().cable_points()[0];
    h.st.vert_sel = vec![first];
    h.steps(2);
    if let Some(p) = h.st.picked_cable_points() {
        h.st.delete_cable_points(&p);
    }
    h.settle();
    eprintln!("  first deleted: {} | errors {:?}", pts(h), errs(h));
    let all = h.st.doc.feature(id).unwrap().cable_points();
    h.st.vert_sel = all.clone();
    h.steps(2);
    let n0 = all.len();
    if let Some(p) = h.st.picked_cable_points() {
        h.st.delete_cable_points(&p);
    }
    h.steps(2);
    eprintln!("  all asked away: {} -> {} points, toast {:?}", n0, h.st.doc.feature(id).unwrap().cable_points().len(), h.st.toast.as_ref().map(|t| t.text.clone()));
    // Ctrl + Z goes through the selection's steps too: until the points change
    let before = pts(h);
    let mut n = 0;
    while pts(h) == before && n < 6 {
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        n += 1;
    }
    eprintln!("  Ctrl + Z ×{n}: {}", pts(h));
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::Y);
    h.hold(Modifiers::NONE);
    h.settle();
    eprintln!("  Ctrl + Y: {}", pts(h));
    h.shot("zero-cable-edit-6-final");
}

/// `bridge-curved` (the list of 18 Dec.: Bridge on curved faces): two
/// blocks apart, the facing top edge of each rounded; in Face mode the two
/// fillets' faces picked by a click and a Shift + click, Ctrl + B bridges
/// them; then a block's side and the other's fillet; Ctrl + Z / Y.
fn bridge_curved(h: &mut Harness) {
    let up = DQuat::IDENTITY;
    let mut d = Doc::default();
    let a = named(&mut d, Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::new(-30.0, 0.0, 0.0), up, "Block A");
    let b = named(&mut d, Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::new(30.0, 0.0, 0.0), up, "Block B");
    let t = |f: u32, s: u16| nurbs_kernel::FaceTag { feature: f, sub: s }.pack();
    let fa = d.add_round(6.0, false, vec![EdgeRef { faces: [t(a, 0), t(a, 2)], at: DVec3::new(-10.0, 20.0, 0.0) }]);
    let fb = d.add_round(6.0, false, vec![EdgeRef { faces: [t(b, 1), t(b, 2)], at: DVec3::new(10.0, 20.0, 0.0) }]);
    let _ = (fa, fb);
    h.reset(d, "Bridge curved");
    h.st.camera.yaw = 0.5;
    h.st.camera.pitch = 0.5;
    h.st.frame_all();
    h.settle();
    let m = |h: &Harness| {
        h.st.model
            .as_ref()
            .map(|m| {
                let v: f64 = m.triangles.iter().map(|t| {
                    let [a, b, c] = t.map(|k| Vec3::from_array(m.positions[k as usize]).as_dvec3());
                    a.dot(b.cross(c)) / 6.0
                }).sum();
                format!("{} faces, volume {:.0}, errors {:?}", m.faces.len(), v.abs(), m.errors)
            })
            .unwrap_or_default()
    };
    eprintln!("  before: {}", m(h));
    h.key(egui::Key::F11);
    let k = 6.0 * (1.0 - std::f32::consts::FRAC_1_SQRT_2);
    let pa = h.screen_of(Vec3::new(-10.0 - k, 20.0 - k, 0.0));
    let pb = h.screen_of(Vec3::new(10.0 + k, 20.0 - k, 0.0));
    h.move_to(pa);
    h.click(pa);
    h.hold(Modifiers::SHIFT);
    h.move_to(pb);
    h.click(pb);
    h.hold(Modifiers::NONE);
    h.steps(3);
    eprintln!("  picked {} faces: {:?}", h.st.face_sel.len(), h.st.face_sel.iter().map(|f| (f.tag >> 16, f.tag & 0xffff)).collect::<Vec<_>>());
    h.shot("zero-bridge-curved-1-picked");
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::B);
    h.hold(Modifiers::NONE);
    h.settle();
    eprintln!("  bridged: {} | toast {:?}", m(h), h.st.toast.as_ref().map(|t| t.text.clone()));
    h.key(egui::Key::Num1);
    h.st.selection.clear();
    h.settle();
    h.shot("zero-bridge-curved-2-made");
    h.st.camera.yaw = 0.0;
    h.st.camera.pitch = 0.05;
    h.settle();
    h.shot("zero-bridge-curved-3-front");
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::Z);
    h.hold(Modifiers::NONE);
    h.settle();
    let mut n = 1;
    while h.st.doc.features.iter().any(|f| f.bridge.is_some()) && n < 5 {
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        n += 1;
    }
    eprintln!("  Ctrl + Z ×{n}: {}", m(h));
}

/// `gear` (Romain 24 nov., 7 h 45: "faire un engrenage avec le array
/// radial"): a spur gear made as a user would, step by step: the disc, a
/// boss, one tooth (a Sketch with its tip rounded, its top edges
/// chamfered), the tooth 24 times round the axis (Array Circle), six
/// lightening holes (one hole, its rim rounded, an Array Circle), the
/// bore and its keyway, the bore's mouth chamfered. Then the count of
/// teeth changed (30), the tooth made wider: every copy follows.
fn gear(h: &mut Harness) {
    use nurbs_kernel::{Array, ArrayKind};
    let mut log: Vec<String> = vec![];
    h.reset(Doc::default(), "Gear");
    let up = DQuat::IDENTITY;
    let circle = |sources: Vec<u32>, count: u32| Array { sources, kind: ArrayKind::Circle, count, step: DVec3::ZERO, count2: 1, step2: DVec3::ZERO, axis: 1, centre: DVec3::ZERO, angle: 360.0 };
    let disc = timed(h, &mut log, "Disc (cylinder r 30)", |d| named(d, Op::Add, Prim::Cylinder { radius: 30.0, height: 8.0 }, DVec3::ZERO, up, "Disc"));
    let boss = timed(h, &mut log, "Boss (cylinder r 11)", |d| named(d, Op::Add, Prim::Cylinder { radius: 11.0, height: 14.0 }, DVec3::new(0.0, -3.0, 0.0), up, "Boss"));
    let e = edges_between(h, (boss, 0), (disc, 1));
    timed(h, &mut log, "Fillet boss foot 1.5", |d| d.add_round(1.5, false, e));
    // one tooth: a trapezoid from inside the disc's rim (r 29) out to r 37,
    // 6 mm wide at its root, 3 at its tip, the tip's corners rounded
    let tooth = timed(h, &mut log, "Tooth (sketch)", |d| {
        let id = named(d, Op::Add, Prim::Profile { x: 8.0, y: 8.0, z: 6.0 }, DVec3::new(33.0, 0.0, 0.0), up, "Tooth");
        d.feature_mut(id).unwrap().profile = Some(nurbs_kernel::doc::Profile { points: vec![[-0.5, -0.5], [0.5, -0.25], [0.5, 0.25], [-0.5, 0.5]], smooth: vec![false; 4], corner: vec![0.0, 0.8, 0.8, 0.0], tension: vec![], open: false, spline: false });
        id
    });
    let mut e = vec![];
    // its top and bottom are flush with the disc's: one face with them
    for sub in 3..14 {
        for (f, s) in [(tooth, 1), (tooth, 2), (disc, 1), (disc, 2)] {
            e.extend(edges_between(h, (f, s), (tooth, sub)));
        }
    }
    eprintln!("  tooth's top and bottom edges: {}", e.len());
    timed(h, &mut log, "Chamfer tooth edges 0.5", |d| d.add_round(0.5, true, e));
    let teeth = timed(h, &mut log, "Array circle x24 (tooth)", |d| d.add_array(circle(vec![tooth], 24)));
    let hole = timed(h, &mut log, "Lightening hole (sub r 5)", |d| named(d, Op::Carve, Prim::Cylinder { radius: 5.0, height: 12.0 }, DVec3::new(19.0, -2.0, 0.0), up, "Hole"));
    let mut e = edges_between(h, (hole, 0), (disc, 1));
    e.extend(edges_between(h, (hole, 0), (disc, 2)));
    timed(h, &mut log, "Fillet hole rims 0.8", |d| d.add_round(0.8, false, e));
    timed(h, &mut log, "Array circle x6 (hole)", |d| d.add_array(circle(vec![hole], 6)));
    let bore = timed(h, &mut log, "Bore (sub r 5)", |d| named(d, Op::Carve, Prim::Cylinder { radius: 5.0, height: 20.0 }, DVec3::new(0.0, -5.0, 0.0), up, "Bore"));
    timed(h, &mut log, "Keyway (sub box)", |d| named(d, Op::Carve, Prim::Box { x: 2.0, y: 20.0, z: 3.0 }, DVec3::new(5.5, -5.0, 0.0), up, "Keyway"));
    let e = edges_between(h, (bore, 0), (boss, 1));
    timed(h, &mut log, "Chamfer bore mouth 0.6", |d| d.add_round(0.6, true, e));
    h.st.frame_all();
    h.settle();
    h.shot("zero-gear-1");
    let (yaw, pitch) = (h.st.camera.yaw, h.st.camera.pitch);
    h.st.camera.pitch = 1.35;
    h.st.frame_all();
    h.settle();
    h.shot("zero-gear-2-top");
    h.st.camera.yaw = yaw + 0.5;
    h.st.camera.pitch = 0.35;
    h.st.camera.dist *= 0.45;
    h.settle();
    h.shot("zero-gear-3-close");
    h.st.camera.yaw = yaw;
    h.st.camera.pitch = pitch;
    h.st.frame_all();
    // the Array selected: its places and grips
    h.st.select(Some(teeth), false);
    h.settle();
    h.shot("zero-gear-4-array");
    // 30 teeth, then the tooth wider: every copy follows
    timed(h, &mut log, "Teeth: 30", |d| {
        if let Some(a) = d.feature_mut(teeth).and_then(|f| f.array.as_mut()) {
            a.count = 30;
        }
    });
    timed(h, &mut log, "Tooth narrower (5 mm)", |d| {
        if let Some(f) = d.feature_mut(tooth) {
            f.prim = Prim::Profile { x: 8.0, y: 8.0, z: 5.0 };
        }
    });
    h.st.select(None, false);
    h.settle();
    h.shot("zero-gear-5-thirty");
    std::fs::write(format!("{}/gear.txt", h.out), log.join("\n") + "\n").ok();
    let save = format!("{}/gear.fnurbs", h.out);
    std::fs::write(&save, serde_json::to_string_pretty(&h.st.doc).unwrap_or_default()).ok();
}

fn stats(v: &[f64]) -> (f64, f64, f64) {
    let mut s = v.to_vec();
    if s.is_empty() {
        return (0.0, 0.0, 0.0);
    }
    s.sort_by(|a, b| a.total_cmp(b));
    (s.iter().sum::<f64>() / s.len() as f64, s[s.len() / 2], *s.last().unwrap())
}

/// The shapes `ids` selected and dragged by the move gizmo's arrow along
/// `axis` (X, Y or Z) for 60 frames at 60 a second, as `perf`: the frames'
/// app time, the kernel's answers meanwhile, the fine model after the
/// release; then undone (`object`).
fn gizmo_drag(h: &mut Harness, log: &mut Vec<String>, label: &str, ids: &[u32], axis: Vec3, shot: &str) {
    // FORME_DRAGS=hub,dome: only the drags whose label has one of these
    if let Ok(only) = std::env::var("FORME_DRAGS") {
        let l = label.to_lowercase();
        if !only.split(',').any(|w| !w.is_empty() && l.contains(&w.to_lowercase())) {
            return;
        }
    }
    h.key(egui::Key::Escape);
    h.key(egui::Key::Num1);
    h.st.selection = ids.to_vec();
    h.key(egui::Key::W);
    h.steps(2);
    h.settle();
    let Some(pivot) = h.st.pivot() else {
        eprintln!("  {label}: no pivot");
        return;
    };
    let pivot = pivot.as_vec3();
    let v = h.st.view();
    let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
    let (a, b) = (h.screen_of(pivot + axis * k * 0.8), h.screen_of(pivot + axis * k * 1.8));
    h.move_to(a);
    h.steps(2);
    let hot = h.st.hot_handle;
    let before = h.st.doc.clone();
    let origin0 = h.st.doc.feature(ids[0]).map(|f| f.origin);
    let abandoned0 = h.st.kernel.abandoned();
    h.press(a, true);
    let mut frames: Vec<[f64; 3]> = vec![];
    let mut answers: Vec<f64> = vec![];
    let mut seen = h.st.model_gen;
    let n = 60;
    let t0 = Instant::now();
    for i in 1..=n {
        let f0 = Instant::now();
        h.pending.push(Event::PointerMoved(a + (b - a) * (i as f32 / n as f32)));
        frames.push(h.frame_timed());
        if h.st.model_gen != seen {
            seen = h.st.model_gen;
            answers.push(h.st.round_ms as f64);
        }
        if let Some(left) = Duration::from_millis(16).checked_sub(f0.elapsed()) {
            std::thread::sleep(left);
        }
    }
    let took = t0.elapsed().as_secs_f64();
    h.press(b, false);
    let t1 = Instant::now();
    h.settle();
    let fine = t1.elapsed().as_secs_f64();
    if !shot.is_empty() {
        h.shot(shot);
    }
    let moved = h.st.doc.feature(ids[0]).zip(origin0).map(|(f, o)| (f.origin - o).length()).unwrap_or(0.0);
    let app = stats(&frames.iter().map(|f| f[0] + f[1]).collect::<Vec<_>>());
    let ans = stats(&answers);
    let errs = h.st.model.as_ref().map_or(0, |m| m.errors.len());
    let gave_up = h.st.kernel.abandoned() - abandoned0;
    let line = format!("{label} ({hot:?}, {moved:.1} mm): {} kernel answers in {took:.1} s ({:.1}/s), each {:.0} ms median, {:.0} max; app {:.1} ms a frame median, {:.1} max; fine model {:.2} s after release; {errs} errors{}", answers.len(), answers.len() as f64 / took, ans.1, ans.2, app.1, app.2, fine, if gave_up > 0 { format!("; {gave_up} builds given up") } else { String::new() });
    eprintln!("  {line}");
    log.push(line);
    back_to(h, log, &before);
}

/// The document's steps undone until it is `before` again (a selection
/// step is not one); said in the log when it is not (`object`).
fn back_to(h: &mut Harness, log: &mut Vec<String>, before: &Doc) {
    for _ in 0..4 {
        if h.st.doc == *before {
            break;
        }
        h.st.undo_doc();
    }
    h.settle();
    if h.st.doc != *before {
        // (a change whose build brought an error may have been undone by
        // the app already, `check_build`, and the undo then went one further)
        let d = &h.st.doc;
        let mut what: Vec<String> = d.features.iter().filter(|f| before.feature(f.id) != Some(*f)).map(|f| format!("{} {}", f.id, f.name)).collect();
        what.extend(before.features.iter().filter(|f| d.feature(f.id).is_none()).map(|f| format!("{} {} gone", f.id, f.name)));
        if d.groups != before.groups {
            what.push("groups".into());
        }
        let line = format!("  NOT BACK: the document differs after the undo ({}), loaded again", what.join(", "));
        eprintln!("{line}");
        log.push(line);
        let name = h.st.doc_name.clone();
        h.reset(before.clone(), &name);
    }
}

/// A setting changed live as a slider does (`begin_live`, then a change a
/// frame for 30 frames, `end_live`): the kernel's answers meanwhile and
/// the fine model after; then undone (`object`).
fn live_change(h: &mut Harness, log: &mut Vec<String>, label: &str, f: impl Fn(&mut Doc, f64)) {
    let before = h.st.doc.clone();
    h.st.begin_live(label);
    let mut answers: Vec<f64> = vec![];
    let mut seen = h.st.model_gen;
    let n = 30;
    let t0 = Instant::now();
    for i in 1..=n {
        let f0 = Instant::now();
        let t = i as f64 / n as f64;
        h.st.live(|d| f(d, t));
        h.frame_timed();
        if h.st.model_gen != seen {
            seen = h.st.model_gen;
            answers.push(h.st.round_ms as f64);
        }
        if let Some(left) = Duration::from_millis(16).checked_sub(f0.elapsed()) {
            std::thread::sleep(left);
        }
    }
    let took = t0.elapsed().as_secs_f64();
    let t1 = Instant::now();
    h.st.end_live();
    h.settle();
    let fine = t1.elapsed().as_secs_f64();
    let ans = stats(&answers);
    let errs = h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
    let line = format!("{label}: {} kernel answers in {took:.1} s, each {:.0} ms median, {:.0} max; fine model {:.2} s after; errors {errs:?}", answers.len(), ans.1, ans.2, fine);
    eprintln!("  {line}");
    log.push(line);
    back_to(h, log, &before);
}

/// One app action timed until the fine model (`object`).
fn timed_act(h: &mut Harness, log: &mut Vec<String>, label: &str, f: impl FnOnce(&mut Harness)) {
    let t0 = Instant::now();
    f(h);
    h.settle();
    let wall = t0.elapsed().as_secs_f64() * 1e3;
    let m = h.st.model.as_ref();
    let line = format!("{:<34} {:>6.0} ms  kernel {:>6.0} ms  {:>4} faces  {} errors", label, wall, m.map_or(0.0, |m| m.ms), m.map_or(0, |m| m.faces.len()), m.map_or(0, |m| m.errors.len()));
    eprintln!("  {line}");
    log.push(line);
}

/// `object` (Romain 21 nov., 20 h 22: "une passe de test de performance en
/// essayant de modéliser un objet"): a quadcopter modelled as a user
/// would, each step one edit timed until its fine model; then the
/// gestures on the finished part (gizmo drags on a late shape, an Array's
/// source, the first shape; a fillet's size and an Array's count changed
/// live; undo, redo, Isolate, Duplicate, Delete). The document is written
/// to `<out>/drone.fnurbs` (FORME_SAVE: elsewhere) for `drag_probe`.
fn object(h: &mut Harness) {
    let mut log: Vec<String> = vec![];
    h.reset(Doc::default(), "Drone");
    let up = DQuat::IDENTITY;
    let t_all = Instant::now();
    eprintln!("  -- modelling");
    let hub = timed(h, &mut log, "Hub (cylinder)", |d| named(d, Op::Add, Prim::Cylinder { radius: 35.0, height: 18.0 }, DVec3::ZERO, up, "Hub"));
    let dome = timed(h, &mut log, "Dome (cylinder)", |d| named(d, Op::Add, Prim::Cylinder { radius: 28.0, height: 8.0 }, DVec3::new(0.0, 18.0, 0.0), up, "Dome"));
    let e = edges_between(h, (dome, 0), (dome, 1));
    let dome_fillet = timed(h, &mut log, "Fillet dome top 4", |d| d.add_round(4.0, false, e));
    let e = edges_between(h, (hub, 0), (hub, 1));
    timed(h, &mut log, "Fillet hub top 3", |d| d.add_round(3.0, false, e));
    let e = edges_between(h, (hub, 0), (hub, 2));
    timed(h, &mut log, "Fillet hub bottom 2", |d| d.add_round(2.0, false, e));
    let arm = timed(h, &mut log, "Arm (box)", |d| named(d, Op::Add, Prim::Box { x: 70.0, y: 10.0, z: 14.0 }, DVec3::new(60.0, 4.0, 0.0), up, "Arm"));
    let motor = timed(h, &mut log, "Motor (cylinder)", |d| named(d, Op::Add, Prim::Cylinder { radius: 13.0, height: 16.0 }, DVec3::new(100.0, 0.0, 0.0), up, "Motor"));
    let recess = timed(h, &mut log, "Motor recess (carve)", |d| named(d, Op::Carve, Prim::Cylinder { radius: 9.0, height: 2.0 }, DVec3::new(100.0, 15.0, 0.0), up, "Recess"));
    let shaft = timed(h, &mut log, "Shaft (cylinder)", |d| named(d, Op::Add, Prim::Cylinder { radius: 3.0, height: 8.0 }, DVec3::new(100.0, 15.0, 0.0), up, "Shaft"));
    let slot = timed(h, &mut log, "Arm lightening cut (carve)", |d| named(d, Op::Carve, Prim::Box { x: 30.0, y: 20.0, z: 6.0 }, DVec3::new(58.0, 0.0, 0.0), up, "Cut"));
    let mut e = edges_between(h, (arm, 2), (arm, 4));
    e.extend(edges_between(h, (arm, 2), (arm, 5)));
    timed(h, &mut log, "Fillet arm top edges 2", |d| d.add_round(2.0, false, e));
    let mut e = vec![];
    for (a, b) in [(0, 4), (0, 5), (1, 4), (1, 5)] {
        e.extend(edges_between(h, (slot, a), (slot, b)));
    }
    timed(h, &mut log, "Fillet cut corners 2.5", |d| d.add_round(2.5, false, e));
    let e = edges_between(h, (motor, 0), (motor, 1));
    timed(h, &mut log, "Fillet motor top 1.5", |d| d.add_round(1.5, false, e));
    let arms = timed(h, &mut log, "Array circle x4 (arm, motor)", |d| {
        d.add_array(nurbs_kernel::Array { sources: vec![arm, motor, recess, shaft, slot], kind: nurbs_kernel::ArrayKind::Circle, count: 4, step: DVec3::ZERO, count2: 1, step2: DVec3::ZERO, axis: 1, centre: DVec3::ZERO, angle: 360.0 })
    });
    timed(h, &mut log, "Battery bay (carve)", |d| named(d, Op::Carve, Prim::Box { x: 40.0, y: 8.0, z: 24.0 }, DVec3::new(0.0, -2.0, 0.0), up, "Bay"));
    let cam = timed(h, &mut log, "Camera (box)", |d| named(d, Op::Add, Prim::Box { x: 20.0, y: 12.0, z: 14.0 }, DVec3::new(0.0, 4.0, 40.0), up, "Camera"));
    let mut e = edges_between(h, (cam, 4), (cam, 0));
    e.extend(edges_between(h, (cam, 4), (cam, 1)));
    timed(h, &mut log, "Fillet camera front corners 2", |d| d.add_round(2.0, false, e));
    let lens = timed(h, &mut log, "Lens (carve, turned)", |d| named(d, Op::Carve, Prim::Cylinder { radius: 4.0, height: 6.0 }, DVec3::new(0.0, 10.0, 44.0), DQuat::from_rotation_x(std::f64::consts::FRAC_PI_2), "Lens"));
    let e = edges_between(h, (lens, 0), (cam, 4));
    timed(h, &mut log, "Chamfer lens mouth 0.8", |d| d.add_round(0.8, true, e));
    let vent = timed(h, &mut log, "Vent (carve)", |d| named(d, Op::Carve, Prim::Box { x: 2.0, y: 4.0, z: 16.0 }, DVec3::new(-12.0, 24.0, 0.0), up, "Vent"));
    timed(h, &mut log, "Array line x5 (vent)", |d| {
        d.add_array(nurbs_kernel::Array { sources: vec![vent], kind: nurbs_kernel::ArrayKind::Line, count: 5, step: DVec3::new(6.0, 0.0, 0.0), count2: 1, step2: DVec3::ZERO, axis: 1, centre: DVec3::ZERO, angle: 360.0 })
    });
    timed(h, &mut log, "Inset camera top 2, -1", |d| d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: cam, sub: 2 }.pack(), at: DVec3::new(0.0, 16.0, 40.0) }, inset: 2.0, depth: -1.0, keep: false, draft: 0.0 }));
    timed(h, &mut log, "Mirror X", |d| d.add_mirror(nurbs_kernel::Mirror { axis: 0, offset: 0.0, flip: false, single: false }));
    let ant = timed(h, &mut log, "Antenna (cylinder)", |d| named(d, Op::Add, Prim::Cylinder { radius: 1.5, height: 20.0 }, DVec3::new(15.0, 24.0, -12.0), up, "Antenna"));
    let e = edges_between(h, (ant, 0), (ant, 1));
    timed(h, &mut log, "Fillet antenna tip 0.75", |d| d.add_round(0.75, false, e));
    let leg1 = timed(h, &mut log, "Leg front (box)", |d| named(d, Op::Add, Prim::Box { x: 4.0, y: 22.0, z: 4.0 }, DVec3::new(22.0, -20.0, 22.0), up, "Leg"));
    let leg2 = timed(h, &mut log, "Leg back (box)", |d| named(d, Op::Add, Prim::Box { x: 4.0, y: 22.0, z: 4.0 }, DVec3::new(22.0, -20.0, -22.0), up, "Leg 2"));
    let mut e = vec![];
    for leg in [leg1, leg2] {
        for (a, b) in [(0, 4), (0, 5), (1, 4), (1, 5)] {
            e.extend(edges_between(h, (leg, a), (leg, b)));
        }
    }
    timed(h, &mut log, "Fillet legs 1", |d| d.add_round(1.0, false, e));
    let t0 = Instant::now();
    h.st.edit_quiet("Group", |d| {
        d.add_group(&[leg1, leg2]);
    });
    h.settle();
    log.push(format!("Group (legs) {:.0} ms", t0.elapsed().as_secs_f64() * 1e3));
    let total = t_all.elapsed().as_secs_f64();
    log.push(format!("modelled in {total:.1} s, {} features", h.st.doc.features.len()));
    eprintln!("  modelled in {total:.1} s");
    h.st.frame_all();
    h.settle();
    h.shot("object/object-1-drone");
    let (yaw, pitch) = (h.st.camera.yaw, h.st.camera.pitch);
    h.st.camera.pitch = 1.2;
    h.st.frame_all();
    h.settle();
    h.shot("object/object-2-top");
    h.st.camera.yaw = yaw + 2.6;
    h.st.camera.pitch = -0.35;
    h.st.frame_all();
    h.settle();
    h.shot("object/object-3-under");
    h.st.camera.yaw = yaw;
    h.st.camera.pitch = pitch;
    h.st.xray = true;
    h.st.frame_all();
    h.settle();
    h.shot("object/object-4-xray");
    h.st.xray = false;
    h.st.frame_all();
    h.settle();
    let save = std::env::var("FORME_SAVE").unwrap_or_else(|_| format!("{}/drone.fnurbs", h.out));
    std::fs::write(&save, h.st.doc.to_json()).ok();
    eprintln!("  saved {save}");

    eprintln!("  -- the whole part built again from nothing");
    let d = h.st.doc.clone();
    let t0 = Instant::now();
    h.reset(d, "Drone");
    log.push(format!("loaded and built from nothing {:.2} s", t0.elapsed().as_secs_f64()));
    eprintln!("  {}", log.last().unwrap());

    eprintln!("  -- gestures");
    gizmo_drag(h, &mut log, "Drag the antenna (late, after the Mirror) along Z", &[ant], Vec3::Z, "object/object-5-antenna-dragged");
    gizmo_drag(h, &mut log, "Drag the camera along Z", &[cam], Vec3::Z, "");
    gizmo_drag(h, &mut log, "Drag the camera along X (across the Mirror's plane)", &[cam], Vec3::X, "object/object-6-camera-across");
    gizmo_drag(h, &mut log, "Drag the vent (an Array's source) along Z", &[vent], Vec3::Z, "");
    gizmo_drag(h, &mut log, "Drag the arm (an Array's source) along X", &[arm], Vec3::X, "object/object-7-arms-longer");
    gizmo_drag(h, &mut log, "Drag the dome (second shape) along Y", &[dome], Vec3::Y, "");
    gizmo_drag(h, &mut log, "Drag the hub (first shape) along X", &[hub], Vec3::X, "");
    live_change(h, &mut log, "Dome fillet 4 to 6 live", |d, t| {
        if let Some(r) = d.feature_mut(dome_fillet).and_then(|f| f.round.as_mut()) {
            r.size = 4.0 + 2.0 * t;
        }
    });
    live_change(h, &mut log, "Arms Array 4 to 6 live", |d, t| {
        if let Some(a) = d.feature_mut(arms).and_then(|f| f.array.as_mut()) {
            a.count = 4 + (t * 2.0).round() as u32;
        }
    });
    timed_act(h, &mut log, "Undo (the legs' fillet)", |h| h.st.undo_doc());
    timed_act(h, &mut log, "Redo", |h| h.st.redo_doc());
    timed_act(h, &mut log, "Isolate the camera", |h| {
        h.st.selection = vec![cam];
        h.steps(1);
        h.st.toggle_isolate();
    });
    timed_act(h, &mut log, "Isolate off", |h| h.st.toggle_isolate());
    timed_act(h, &mut log, "Duplicate the antenna", |h| {
        h.st.selection = vec![ant];
        h.steps(1);
        h.st.duplicate_selected();
    });
    timed_act(h, &mut log, "Undo the copy", |h| h.st.undo_doc());
    timed_act(h, &mut log, "Delete the camera", |h| {
        h.st.selection = vec![cam];
        h.steps(1);
        h.st.delete_selected();
    });
    timed_act(h, &mut log, "Undo the delete", |h| h.st.undo_doc());
    let path = format!("{}/object.txt", h.out);
    std::fs::write(&path, log.join("\n") + "\n").ok();
    eprintln!("  written {path}");
}

/// What a user's gesture left: the new journal lines, the model's errors,
/// the toast. One line in the log; "!!" when something was refused.
struct UserLog {
    dir: &'static str,
    lines: Vec<String>,
    /// How many journal lines were seen (the user scenario's, kept).
    #[allow(dead_code)]
    seen: usize,
    prev: Vec<String>,
    problems: usize,
}

impl UserLog {
    fn note(&mut self, h: &mut Harness, label: &str, shot: &str) {
        let t0 = Instant::now();
        h.steps(2);
        h.settle();
        h.steps(3);
        let ms = t0.elapsed().as_secs_f64() * 1e3;
        let all: Vec<String> = h.st.journal.iter().map(|j| format!("{} {}{}", j.kind, j.what, if j.errors.is_empty() { String::new() } else { format!(" [{}]", j.errors.join(" | ")) })).collect();
        // the journal keeps its last lines only: what is new is what
        // follows the longest end of the lines seen before
        let keep = (0..=self.prev.len()).find(|&k| self.prev.len() - k <= all.len() && self.prev[k..] == all[..self.prev.len() - k]).map(|k| self.prev.len() - k).unwrap_or(0);
        let fresh: Vec<String> = all[keep..].to_vec();
        self.seen = all.len();
        self.prev = all.clone();
        let m = h.st.model.as_ref();
        let errors = m.map(|m| m.errors.clone()).unwrap_or_default();
        let toast = h.st.toast.as_ref().map(|t| format!("{}{}", if t.warn { "WARN " } else { "" }, t.text)).unwrap_or_default();
        let bad = fresh.iter().any(|l| l.starts_with("auto-undo")) || !errors.is_empty() || (toast.starts_with("WARN") && fresh.iter().any(|l| l.starts_with("toast")));
        if bad {
            self.problems += 1;
        }
        let line = format!("{} {label}: {} faces, {} edges, {} steps, {ms:.0} ms | journal {:?} | errors {:?} | toast {:?}", if bad { "!!" } else { "ok" }, m.map(|m| m.faces.len()).unwrap_or(0), m.map(|m| m.edges.len()).unwrap_or(0), h.st.doc.features.len(), fresh, errors, toast);
        eprintln!("  {line}");
        self.lines.push(line);
        if !shot.is_empty() {
            h.shot(&format!("{}/{shot}", self.dir));
        }
    }
}

/// The move gizmo's arrow along `axis` dragged by `mm` (real pointer events).
fn user_arrow(h: &mut Harness, axis: Vec3, mm: f32) -> bool {
    h.steps(2);
    let Some(pivot) = h.st.pivot() else { return false };
    let pivot = pivot.as_vec3();
    let v = h.st.view();
    let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
    let a = h.screen_of(pivot + axis * k * 0.8);
    let b = h.screen_of(pivot + axis * (k * 0.8 + mm));
    h.move_to(a);
    h.steps(2);
    let hot = h.st.hot_handle.is_some();
    h.drag(a, b, 12, true);
    hot
}

/// A user models a small handheld radio the polygon way (Romain 28 nov.:
/// "Refait des test de modélisations d'un objet en simulant un utilisateur…
/// se rapprocher du feeling de la modélisation polygonale"): keys and
/// pointer events only, each gesture logged with what the app answered.
fn user(h: &mut Harness) {
    let mut log = UserLog { dir: "user", lines: vec![], seen: 0, prev: vec![], problems: 0 };
    h.reset(Doc::default(), "Radio");
    h.st.camera.target = Vec3::new(0.0, 48.0, 0.0);
    h.st.camera.yaw = 0.65;
    h.st.camera.pitch = 0.45;
    h.st.camera.dist = 230.0;
    h.steps(3);
    let w = |h: &Harness, x: f32, y: f32, z: f32| h.screen_of(Vec3::new(x, y, z));
    // 1. the body: Cube, base dragged on the ground, height by the pointer
    h.key(egui::Key::B);
    let (a, b) = (w(h, -20.0, 0.0, -10.0), w(h, 20.0, 0.0, 10.0));
    h.drag(a, b, 10, true);
    h.steps(2);
    let top = w(h, 20.0, 60.0, 10.0);
    for i in 1..=10 {
        h.move_to(b + (top - b) * (i as f32 / 10.0));
    }
    h.click(top);
    log.note(h, "Cube 40 x 60 x 20 drawn", "01-body");
    // the height the pointer gave (on the grid)
    let top_y = h.st.doc.features.first().map(|f| match f.prim { Prim::Box { y, .. } => y as f32, _ => 60.0 }).unwrap_or(60.0);
    eprintln!("    height {top_y}");
    // 2. Face mode, the top face: Inset (I) then Shift + drag up (the antenna's foot)
    h.key(egui::Key::F11);
    let p = w(h, 0.0, top_y, 0.0);
    h.steps(40);
    h.move_to(p);
    h.steps(2);
    eprintln!("    hover: face {:?}, handle {:?}, over ui {}", h.st.hover_face, h.st.hot_handle, h.ctx.is_pointer_over_egui());
    h.click(p);
    log.note(h, "Face mode, top face clicked", "");
    eprintln!("    faces picked {}", h.st.face_sel.len());
    h.key(egui::Key::I);
    log.note(h, "I: inset on the top", "02-inset-top");
    // the inset's inner face picked, pulled up by Shift + drag
    h.key(egui::Key::Escape);
    h.key(egui::Key::F11);
    h.click(p);
    h.steps(2);
    h.hold(Modifiers::SHIFT);
    h.drag(p, w(h, 0.0, top_y + 8.0, 0.0), 12, true);
    h.hold(Modifiers::NONE);
    log.note(h, "Shift + drag: the inner face extruded 8 up", "03-extrude-top");
    // 3. the front face (+Z): inset, then pushed in (the screen's recess)
    h.key(egui::Key::Escape);
    h.key(egui::Key::F11);
    let fr = w(h, 0.0, 38.0, 10.0);
    h.click(fr);
    h.key(egui::Key::I);
    log.note(h, "I: inset on the front", "");
    h.key(egui::Key::Escape);
    h.key(egui::Key::F11);
    h.click(fr);
    h.hold(Modifiers::SHIFT);
    h.drag(fr, w(h, 0.0, 38.0, 8.5), 12, true);
    h.hold(Modifiers::NONE);
    log.note(h, "Shift + drag: the front's inner face pushed in", "04-screen");
    // 4. the Knife: a loop cut round the body at a third of its height
    h.key(egui::Key::Escape);
    h.key(egui::Key::K);
    let e = w(h, 20.0, 20.0, 10.0);
    h.hold(Modifiers::CTRL | Modifiers::SHIFT);
    h.move_to(e);
    h.steps(2);
    h.shot("user/05-loop-preview");
    h.click(e);
    h.hold(Modifiers::NONE);
    log.note(h, "Knife, Ctrl + Shift + click: loop cut at y 20", "06-loop");
    h.key(egui::Key::Escape);
    // 5. Edge mode: the loop's edge on the +X side double-clicked (its loop), moved up 5
    h.key(egui::Key::F10);
    let le = w(h, 20.0, 20.0, 0.0);
    h.click(le);
    h.click(le);
    log.note(h, "Edge mode, double-click on the loop's edge", "07-loop-picked");
    eprintln!("    edges picked {}", h.st.edge_sel.len());
    h.key(egui::Key::W);
    let hot = user_arrow(h, Vec3::Y, 5.0);
    log.note(h, &format!("W, Y arrow: the loop moved up 5 (arrow under the pointer: {hot})"), "08-loop-moved");
    // 6. one edge of the side pulled out (Move edge along X)
    h.key(egui::Key::Escape);
    h.key(egui::Key::F10);
    let le = h.st.model.as_ref().and_then(|m| m.edges.iter().filter(|e| !e.seam && e.pts.len() >= 2).map(|e| (e.pts[0], e.pts[e.pts.len() - 1])).find(|(a, b)| (a[0] - 20.0).abs() < 0.01 && (b[0] - 20.0).abs() < 0.01 && (a[1] - b[1]).abs() < 0.01 && a[1] > 5.0 && a[1] < 22.0)).map(|(a, b)| Vec3::new(20.0, a[1], (a[2] + b[2]) * 0.5));
    if let Some(le) = le {
        h.click(h.screen_of(le));
        eprintln!("    edge at {le:?}, picked {}", h.st.edge_sel.len());
        let hot = user_arrow(h, Vec3::X, 4.0);
        log.note(h, &format!("X arrow: the side's loop edge pulled out 4 (arrow: {hot})"), "09-edge-out");
    } else {
        eprintln!("    no loop edge on the +X side");
    }
    // 7. Vertex mode: a top corner pulled in
    h.key(egui::Key::Escape);
    h.key(egui::Key::F9);
    h.click(w(h, 20.0, top_y, 10.0));
    eprintln!("    vertices picked {}", h.st.vert_sel.len());
    let hot = user_arrow(h, Vec3::X, -5.0);
    log.note(h, &format!("Vertex mode, X arrow: a top corner pulled in 5, past the inset's line 2 mm in (arrow: {hot})"), "10-vertex-too-far");
    h.steps(200);
    h.key(egui::Key::Escape);
    h.key(egui::Key::F9);
    h.click(w(h, 20.0, top_y, 10.0));
    let hot = user_arrow(h, Vec3::Y, -1.5);
    log.note(h, &format!("Vertex mode, Y arrow: the same corner pulled down 1.5 (arrow: {hot})"), "10-vertex");
    h.steps(200);
    // 8. Edge mode: the two back upright edges, Ctrl + F, then the strip's slider
    h.key(egui::Key::Escape);
    h.st.camera.yaw = 0.65 + std::f32::consts::PI;
    h.steps(3);
    h.key(egui::Key::F10);
    h.click(w(h, -20.0, 10.0, -10.0));
    h.hold(Modifiers::SHIFT);
    h.click(w(h, 20.0, 10.0, -10.0));
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("    back edges picked {}", h.st.edge_sel.len());
    h.shot("user/11-edges-picked");
    // the Radius slider of the docked strip pressed while the edges are
    // only picked: the fillet is made and the slider must stay under the
    // pointer for the rest of the drag
    let strip = |h: &Harness| h.ctx.memory(|m| m.area_rect(egui::Id::new("op-pop")));
    if let Some(r) = strip(h) {
        let at = |t: f32| pos2(r.min.x + 21.0 + t * 230.0, r.min.y + 123.0);
        h.press(at(0.15), true);
        let mut sizes = vec![];
        for i in 1..=14 {
            h.move_to(at(0.15 + 0.03 * i as f32));
            h.steps(2);
            sizes.push(h.st.doc.features.iter().rev().find_map(|f| f.round.as_ref().map(|r| r.size)).unwrap_or(0.0));
        }
        h.shot("user/12-slider-held");
        let r2 = strip(h);
        h.press(at(0.57), false);
        let mono = sizes.windows(2).all(|p| p[1] + 1e-9 >= p[0]);
        log.note(h, &format!("the Radius slider pressed on picked edges and dragged: sizes {:?}, growing {mono}, the strip moved {:?}", sizes.iter().map(|s| (s * 100.0).round() / 100.0).collect::<Vec<_>>(), r2.map(|q| q.min - r.min)), "13-fillet");
    } else {
        eprintln!("    no operation strip");
    }
    // 9. the front's upright edges: Ctrl + F (one step at the last size)
    h.key(egui::Key::Escape);
    h.st.camera.yaw = 0.65;
    h.steps(3);
    h.key(egui::Key::F10);
    h.click(w(h, -20.0, 10.0, 10.0));
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::F);
    h.hold(Modifiers::NONE);
    log.note(h, "Ctrl + F on the front left upright edge", "14-ctrl-f");
    // 10. Ctrl + B: the antenna foot's top edge chamfered
    h.key(egui::Key::Escape);
    h.key(egui::Key::F10);
    let te = h.st.model.as_ref().and_then(|m| m.edges.iter().filter(|e| e.pts.len() >= 2).map(|e| (Vec3::from(e.pts[0]), Vec3::from(e.pts[e.pts.len() - 1]))).filter(|(a, b)| (a.y - top_y - 8.0).abs() < 0.01 && (b.y - top_y - 8.0).abs() < 0.01).map(|(a, b)| (a + b) * 0.5).max_by(|a, b| (a.x + a.z).partial_cmp(&(b.x + b.z)).unwrap()));
    if let Some(te) = te {
        h.click(h.screen_of(te));
        h.click(h.screen_of(te));
        eprintln!("    antenna top loop: {} edges", h.st.edge_sel.len());
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::B);
        h.hold(Modifiers::NONE);
        log.note(h, "double-click the foot's top edge, Ctrl + B", "15-chamfer");
    } else {
        eprintln!("    no top edge at y 68");
    }
    // 11. a knob: a Cylinder drawn on the front face, below the screen
    h.key(egui::Key::Escape);
    h.key(egui::Key::F8);
    h.key(egui::Key::C);
    let c = w(h, 8.0, 10.0, 10.0);
    h.drag(c, w(h, 12.0, 10.0, 10.0), 8, true);
    h.steps(2);
    let up = w(h, 12.0, 10.0, 14.0);
    h.move_to(up);
    h.steps(2);
    h.click(up);
    log.note(h, "Cylinder drawn on the front face (a knob)", "16-knob");
    // 12. the side face pulled out in Face mode with the gizmo
    h.key(egui::Key::Escape);
    h.key(egui::Key::F11);
    h.click(w(h, 20.0, 40.0, 0.0));
    eprintln!("    side faces picked {}", h.st.face_sel.len());
    h.key(egui::Key::W);
    let hot = user_arrow(h, Vec3::X, 3.0);
    log.note(h, &format!("Face mode, X arrow: the side's upper face moved out 3 (arrow: {hot})"), "17-face-moved");
    // 13. undo five times, redo five times: the same document
    let before = serde_json::to_string(&h.st.doc).unwrap_or_default();
    h.hold(Modifiers::CTRL);
    for _ in 0..5 {
        h.key(egui::Key::Z);
    }
    h.hold(Modifiers::NONE);
    log.note(h, "Ctrl + Z five times", "18-undone");
    h.hold(Modifiers::CTRL);
    for _ in 0..5 {
        h.key(egui::Key::Y);
    }
    h.hold(Modifiers::NONE);
    let same = serde_json::to_string(&h.st.doc).unwrap_or_default() == before;
    log.note(h, &format!("Ctrl + Y five times: the same document {same}"), "19-redone");
    // 14. Object mode: the whole radio seen from both sides
    h.key(egui::Key::Escape);
    h.key(egui::Key::F8);
    h.steps(2);
    h.shot("user/20-final-front");
    h.st.camera.yaw = 0.65 + std::f32::consts::PI;
    h.steps(3);
    h.shot("user/21-final-back");
    for f in &h.st.doc.features {
        eprintln!("    {} ({})", f.name, f.kind_label());
    }
    eprintln!("  user: {} gestures, {} with a problem", log.lines.len(), log.problems);
    std::fs::write(format!("{}/user.txt", h.out), log.lines.join("\n") + "\n").ok();
    if let Ok(path) = std::env::var("FORME_SAVE") {
        std::fs::write(path, serde_json::to_string_pretty(&h.st.doc).unwrap_or_default()).ok();
    }
}

fn gun_cam(h: &mut Harness, yaw: f32, pitch: f32, dist: f32, target: Vec3) {
    h.st.camera.target = target;
    h.st.camera.yaw = yaw;
    h.st.camera.pitch = pitch;
    h.st.camera.dist = dist;
    h.steps(3);
}

/// A user models a pistol the polygon way (Romain 28 nov., 20 h 29:
/// "Continue sur la modélisation d'un gun avec même idée de tester et
/// éprouver les algorithmes"): keys and pointer events, each gesture logged.
fn gun(h: &mut Harness) {
    let mut log = UserLog { dir: "gun", lines: vec![], seen: 0, prev: vec![], problems: 0 };
    let only: Option<usize> = std::env::var("FORME_GUN_UPTO").ok().and_then(|s| s.parse().ok());
    let upto = |n: usize| only.map(|m| n <= m).unwrap_or(true);
    h.reset(Doc::default(), "Gun");
    let mid = Vec3::new(0.0, 50.0, 0.0);
    gun_cam(h, 0.65, 0.45, 330.0, Vec3::new(0.0, 15.0, 0.0));
    let w = |h: &Harness, x: f32, y: f32, z: f32| h.screen_of(Vec3::new(x, y, z));
    // 1. the receiver: a Cube 120 x 30 x 24 on the ground
    h.key(egui::Key::B);
    let (a, b) = (w(h, -60.0, 0.0, -12.0), w(h, 60.0, 0.0, 12.0));
    h.drag(a, b, 10, true);
    h.steps(2);
    let top = w(h, 60.0, 30.0, 12.0);
    for i in 1..=10 {
        h.move_to(b + (top - b) * (i as f32 / 10.0));
    }
    h.click(top);
    log.note(h, "Cube 120 x 30 x 24 drawn (the receiver)", "01-receiver");
    let hy = h.st.doc.features.first().map(|f| match f.prim { Prim::Box { y, .. } => y as f32, _ => 30.0 }).unwrap_or(30.0);
    // 2. Object mode: moved up 50 by the gizmo
    h.key(egui::Key::Escape);
    h.key(egui::Key::F8);
    h.click(w(h, 0.0, hy, 0.0));
    h.key(egui::Key::W);
    let hot = user_arrow(h, Vec3::Y, 50.0);
    log.note(h, &format!("W, Y arrow: the receiver moved up 50 (arrow: {hot})"), "02-up");
    let y0 = h.st.doc.features.first().map(|f| f.origin.y as f32).unwrap_or(50.0);
    let y1 = y0 + hy;
    eprintln!("    receiver from y {y0} to {y1}");
    gun_cam(h, 0.65, 0.45, 330.0, mid);
    // 3. four loop cuts round the receiver (grip and guard post)
    h.key(egui::Key::Escape);
    h.key(egui::Key::K);
    for x in [-52.0f32, -30.0, -2.0, 4.0] {
        let e = w(h, x, y1, 12.0);
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.move_to(e);
        h.steps(2);
        h.click(e);
        h.hold(Modifiers::NONE);
        log.note(h, &format!("Knife, Ctrl + Shift + click: loop cut at x {x}"), "");
    }
    h.shot("gun/03-loops");
    h.key(egui::Key::Escape);
    if upto(4) {
        // 4. from below: the bottom face between the first two loops pulled down 40 (the grip)
        gun_cam(h, 0.65, -0.55, 330.0, mid);
        h.key(egui::Key::F11);
        let p = w(h, -41.0, y0, 0.0);
        h.click(p);
        eprintln!("    grip face picked {}", h.st.face_sel.len());
        h.hold(Modifiers::SHIFT);
        h.drag(p, w(h, -41.0, y0 - 40.0, 0.0), 14, true);
        h.hold(Modifiers::NONE);
        log.note(h, "Shift + drag: the grip pulled 40 down", "04-grip");
    }
    let gy = y0 - 40.0;
    if upto(5) {
        // 5. the grip's bottom face moved back 12 (a slanted grip)
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(w(h, -41.0, gy, 0.0));
        eprintln!("    grip bottom picked {}", h.st.face_sel.len());
        h.key(egui::Key::W);
        let hot = user_arrow(h, Vec3::X, -12.0);
        log.note(h, &format!("Face mode, X arrow: the grip's bottom moved back 12 (arrow: {hot})"), "05-grip-slant");
    }
    if upto(6) {
        // 6. the guard's post pulled 20 down
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let p = w(h, 1.0, y0, 0.0);
        h.click(p);
        eprintln!("    post face picked {}", h.st.face_sel.len());
        h.hold(Modifiers::SHIFT);
        h.drag(p, w(h, 1.0, y0 - 20.0, 0.0), 12, true);
        h.hold(Modifiers::NONE);
        log.note(h, "Shift + drag: the guard's post pulled 20 down", "06-post");
    }
    // the grip's front edge on +Z at height y (after the slant)
    let gx = |y: f32| -30.0 - 12.0 * (y0 - y) / 40.0;
    if upto(7) {
        // 7. loop cuts round the grip (two) and the post (one): a band on each
        gun_cam(h, 0.65, 0.1, 330.0, Vec3::new(0.0, 35.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::K);
        for (x, y) in [(gx(y0 - 14.0), y0 - 14.0), (gx(y0 - 20.0), y0 - 20.0), (4.0, y0 - 14.0)] {
            let e = w(h, x, y, 12.0);
            h.hold(Modifiers::CTRL | Modifiers::SHIFT);
            h.move_to(e);
            h.steps(2);
            h.click(e);
            h.hold(Modifiers::NONE);
            log.note(h, &format!("Knife loop at ({x:.1}, {y:.0})"), "");
        }
        h.shot("gun/07-bands");
        h.key(egui::Key::Escape);
    }
    if upto(8) {
        // 8. the grip's band and the post's lower rear face bridged (the trigger guard)
        h.key(egui::Key::F11);
        gun_cam(h, 0.5, 0.0, 330.0, Vec3::new(0.0, 35.0, 0.0));
        h.click(w(h, gx(y0 - 17.0), y0 - 17.0, 0.0));
        eprintln!("    band picked {}", h.st.face_sel.len());
        gun_cam(h, -0.5, 0.0, 330.0, Vec3::new(0.0, 35.0, 0.0));
        h.hold(Modifiers::SHIFT);
        h.click(w(h, -2.0, y0 - 17.0, 0.0));
        h.hold(Modifiers::NONE);
        h.steps(2);
        eprintln!("    band + post picked {}", h.st.face_sel.len());
        h.shot("gun/08-two-faces");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::B);
        h.hold(Modifiers::NONE);
        gun_cam(h, 0.65, 0.1, 330.0, Vec3::new(0.0, 35.0, 0.0));
        log.note(h, "Ctrl + B in Face mode: the band and the post bridged (the trigger guard)", "09-guard");
    }
    let yc = (y0 + y1) * 0.5;
    if upto(9) {
        // 9. the barrel: a Cylinder drawn on the front face, pulled 45 out
        h.key(egui::Key::Escape);
        h.key(egui::Key::F8);
        gun_cam(h, 1.0, 0.3, 330.0, Vec3::new(30.0, 50.0, 0.0));
        h.key(egui::Key::C);
        let c = w(h, 60.0, yc, 0.0);
        h.drag(c, w(h, 60.0, yc, 8.0), 8, true);
        h.steps(2);
        let out = w(h, 105.0, yc, 8.0);
        for i in 1..=8 {
            h.move_to(w(h, 60.0 + 45.0 * i as f32 / 8.0, yc, 8.0));
        }
        h.click(out);
        log.note(h, "Cylinder drawn on the front face, pulled 45 out (the barrel)", "10-barrel");
    }
    let bl = h.st.doc.features.iter().rev().find_map(|f| match f.prim { Prim::Cylinder { height, .. } => Some(height as f32), _ => None }).unwrap_or(45.0);
    eprintln!("    barrel length {bl}");
    if upto(10) {
        // 10. the bore: X (Sub), a Cylinder on the barrel's end pushed 30 in
        h.key(egui::Key::Escape);
        h.key(egui::Key::X);
        h.key(egui::Key::C);
        let c = w(h, 60.0 + bl, yc, 0.0);
        h.drag(c, w(h, 60.0 + bl, yc, 5.0), 8, true);
        h.steps(2);
        for i in 1..=8 {
            h.move_to(w(h, 60.0 + bl - 30.0 * i as f32 / 8.0, yc, 5.0));
        }
        h.click(w(h, 30.0 + bl, yc, 5.0));
        log.note(h, "X then Cylinder on the barrel's end pushed 30 in (the bore)", "11-bore");
        h.key(egui::Key::Escape);
        h.key(egui::Key::X);
    }
    if upto(11) {
        // 11. the top rail: the front top face inset then pulled 4 up
        gun_cam(h, 0.65, 0.55, 330.0, mid);
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let p = w(h, 32.0, y1, 0.0);
        h.click(p);
        eprintln!("    top face picked {}", h.st.face_sel.len());
        h.key(egui::Key::I);
        log.note(h, "I: inset on the front top face", "");
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(p);
        h.hold(Modifiers::SHIFT);
        h.drag(p, w(h, 32.0, y1 + 4.0, 0.0), 12, true);
        h.hold(Modifiers::NONE);
        log.note(h, "Shift + drag: the rail pulled 4 up", "12-rail");
    }
    if upto(12) {
        // 12. a vent: the Slot by hand (Shift + S) in Sub on the +Z flank, then an Array of 4
        gun_cam(h, 0.25, 0.15, 260.0, Vec3::new(20.0, 60.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F8);
        h.key(egui::Key::X);
        h.hold(Modifiers::SHIFT);
        h.key(egui::Key::S);
        h.hold(Modifiers::NONE);
        h.steps(2);
        let (a, b) = (w(h, 14.0, yc + 3.0, 12.0), w(h, 22.0, yc + 3.0, 12.0));
        h.drag(a, b, 10, true);
        h.steps(2);
        let wd = w(h, 18.0, yc + 4.5, 12.0);
        h.move_to(wd);
        h.steps(2);
        h.click(wd);
        h.steps(2);
        let inn = wd + egui::vec2(0.0, 24.0);
        for i in 1..=6 {
            h.move_to(wd + egui::vec2(0.0, 4.0 * i as f32));
        }
        h.steps(2);
        h.click(inn);
        log.note(h, "Shift + S: a slot drawn on the flank, 3 deep (a vent)", "13-vent");
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        log.note(h, "Ctrl + Shift + D: the vent in an Array of 4", "14-vents");
        h.key(egui::Key::Escape);
        h.key(egui::Key::X);
    }
    if upto(13) {
        // 13. the scene's Mirror across Z (the Mirror bar's Z): the vents on both flanks
        h.key(egui::Key::Escape);
        h.hold(Modifiers::ALT);
        h.key(egui::Key::M);
        h.hold(Modifiers::NONE);
        log.note(h, "Alt + M: the scene's Mirror (across X as it comes)", "");
        if let Some(m) = h.st.doc.features.iter().rev().find_map(|f| f.mirror) {
            h.st.set_scene_mirror(nurbs_kernel::Mirror { axis: 2, offset: 0.0, ..m }, true);
        }
        log.note(h, "the Mirror bar's Z: across Z", "15-mirror");
        gun_cam(h, 0.25 + std::f32::consts::PI, 0.15, 300.0, Vec3::new(0.0, 50.0, 0.0));
        h.shot("gun/16-mirror-back");
    }
    let edge_mid = |h: &Harness, ok: &dyn Fn(Vec3, Vec3) -> bool| -> Option<Vec3> { h.st.model.as_ref().and_then(|m| m.edges.iter().filter(|e| !e.seam && e.pts.len() >= 2).map(|e| (Vec3::from(e.pts[0]), Vec3::from(e.pts[e.pts.len() - 1]), Vec3::from(e.pts[e.pts.len() / 2]))).find(|(a, b, _)| ok(*a, *b)).map(|(a, b, m)| if (a - b).length() < 1e-3 { m } else { (a + b) * 0.5 })) };
    if let Ok(path) = std::env::var("FORME_SAVE_PRE") {
        std::fs::write(path, serde_json::to_string_pretty(&h.st.doc).unwrap_or_default()).ok();
    }
    if upto(14) {
        // 14. the grip's back edge on +Z: double-click, Ctrl + F
        gun_cam(h, -0.75, 0.05, 300.0, Vec3::new(-20.0, 40.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        let back = |p: Vec3| p.z > 11.9 && p.y < y0 + 0.01 && (p.x - (-52.0 - 12.0 * (y0 - p.y) / 40.0)).abs() < 0.05;
        let mids: Vec<Vec3> = h.st.model.as_ref().map(|m| m.edges.iter().filter(|e| !e.seam && e.pts.len() >= 2).map(|e| (Vec3::from(e.pts[0]), Vec3::from(e.pts[e.pts.len() - 1]))).filter(|(a, b)| back(*a) && back(*b) && (a.y - b.y).abs() > 1.0).map(|(a, b)| (a + b) * 0.5).collect()).unwrap_or_default();
        for (i, m) in mids.iter().enumerate() {
            if i == 1 {
                h.hold(Modifiers::SHIFT);
            }
            h.click(h.screen_of(*m));
        }
        h.hold(Modifiers::NONE);
        h.steps(2);
        eprintln!("    grip back edge: {} pieces, {} picked", mids.len(), h.st.edge_sel.len());
        h.shot("gun/17-grip-edges");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::F);
        h.hold(Modifiers::NONE);
        log.note(h, "the grip's back edge (click, Shift + click its pieces), Ctrl + F", "18-grip-fillet");
        // 14b. the grip's fillet dragged in the view: bigger
        gun_cam(h, -0.75, 0.05, 220.0, Vec3::new(-40.0, 35.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        let ff = h.st.model.as_ref().and_then(|m| {
            let id = h.st.doc.features.iter().find(|f| f.name == "Fillet").map(|f| f.id)?;
            m.faces.iter().filter(|f| f.tag.is_some_and(|t| t.feature == id) && f.point[2] > 0.0).map(|f| Vec3::new(f.point[0] as f32, f.point[1] as f32, f.point[2] as f32)).min_by(|a, b| (a.y - 30.0).abs().total_cmp(&(b.y - 30.0).abs()))
        });
        if let Some(ff) = ff {
            let a = h.screen_of(ff);
            h.drag(a, a + egui::vec2(22.0, 0.0), 12, true);
            let size = h.st.doc.features.iter().find(|f| f.name == "Fillet").and_then(|f| f.round.as_ref().map(|r| r.size)).unwrap_or(0.0);
            log.note(h, &format!("a drag on the grip's fillet: its size {size:.2}"), "18b-fillet-bigger");
        } else {
            eprintln!("    no fillet face");
        }
    }
    if upto(15) {
        // 15. the receiver's top back edge run: double-click, Ctrl + F
        gun_cam(h, -0.65, 0.5, 330.0, mid);
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        let p = w(h, -41.0, y1, 12.0);
        h.click(p);
        h.click(p);
        eprintln!("    top run: {} picked", h.st.edge_sel.len());
        h.shot("gun/19-top-run");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::F);
        h.hold(Modifiers::NONE);
        log.note(h, "double-click the receiver's top edge, Ctrl + F", "20-top-fillet");
    }
    if upto(16) {
        // 16. the muzzle's rim chamfered: Ctrl + B
        gun_cam(h, 1.0, 0.3, 260.0, Vec3::new(60.0, 60.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        let e = edge_mid(h, &|a, b| (a.x - 60.0 - bl).abs() < 0.01 && (b.x - 60.0 - bl).abs() < 0.01);
        let rim = h.st.model.as_ref().and_then(|m| m.edges.iter().filter(|e| !e.seam && e.pts.len() > 4 && e.pts.iter().all(|p| (p[0] - 60.0 - bl).abs() < 0.01)).map(|e| (Vec3::from(e.pts[e.pts.len() / 3]), e.pts.iter().map(|p| ((p[1] - yc).powi(2) + p[2].powi(2)).sqrt()).fold(0.0f32, f32::max))).max_by(|a, b| a.1.partial_cmp(&b.1).unwrap()));
        let _ = e;
        if let Some((p, r)) = rim {
            h.click(h.screen_of(p));
            eprintln!("    muzzle rim r {r}: {} picked", h.st.edge_sel.len());
            h.hold(Modifiers::CTRL);
            h.key(egui::Key::B);
            h.hold(Modifiers::NONE);
            log.note(h, "the muzzle's rim, Ctrl + B", "21-muzzle");
        } else {
            eprintln!("    no muzzle rim");
        }
    }
    if upto(17) {
        // 17. the receiver's back top edge pushed forward 6 (a slanted back)
        gun_cam(h, -1.0, 0.5, 300.0, Vec3::new(-30.0, 50.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        let e = edge_mid(h, &|a, b| a.x < -59.9 && b.x < -59.9 && (a.y - b.y).abs() < 0.01 && a.y > y1 - 3.0 && (a.z - b.z).abs() > 5.0);
        if let Some(e) = e {
            h.click(h.screen_of(e));
            eprintln!("    back top edge at {e:?}: {} picked", h.st.edge_sel.len());
            h.key(egui::Key::W);
            let hot = user_arrow(h, Vec3::X, 6.0);
            log.note(h, &format!("Edge mode, X arrow: the back top edge pushed forward 6 (arrow: {hot})"), "22-back-slant");
            if let Ok(path) = std::env::var("FORME_SAVE_EDGE") {
                // (a move taken back at once: done again for the file, then undone)
                let n = h.st.doc.features.len();
                h.st.redo();
                if h.st.doc.features.len() > n {
                    std::fs::write(path, serde_json::to_string_pretty(&h.st.doc).unwrap_or_default()).ok();
                    h.st.undo();
                }
                h.settle();
            }
        } else {
            eprintln!("    no back top edge");
        }
    }
    if upto(18) {
        // 18. a vertex of the grip's foot pulled back 3
        gun_cam(h, -0.75, -0.2, 260.0, Vec3::new(-30.0, 30.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F9);
        let v = h.st.model.as_ref().and_then(|m| m.edges.iter().flat_map(|e| [e.pts[0], e.pts[e.pts.len() - 1]]).map(Vec3::from).filter(|p| (p.y - gy).abs() < 0.01 && p.z > 11.9).min_by(|a, b| a.x.partial_cmp(&b.x).unwrap()));
        if let Some(v) = v {
            h.click(h.screen_of(v));
            eprintln!("    foot vertex at {v:?}: {} picked", h.st.vert_sel.len());
            h.key(egui::Key::W);
            let hot = user_arrow(h, Vec3::X, -3.0);
            log.note(h, &format!("Vertex mode, X arrow: the foot's back corner pulled back 3 (arrow: {hot})"), "23-foot-vertex");
        }
    }
    if upto(19) {
        // 19b. the trigger: a Cube drawn under the receiver, inside the guard
        gun_cam(h, 0.65, -0.5, 240.0, Vec3::new(-15.0, 40.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F8);
        h.key(egui::Key::B);
        let (a, b) = (w(h, -20.0, y0, -2.0), w(h, -15.0, y0, 2.0));
        h.drag(a, b, 8, true);
        h.steps(2);
        for i in 1..=6 {
            h.move_to(w(h, -15.0, y0 - 9.0 * i as f32 / 6.0, 2.0));
        }
        h.click(w(h, -15.0, y0 - 9.0, 2.0));
        log.note(h, "Cube drawn under the receiver, 9 down (the trigger)", "23b-trigger");
        // 19c. the grip's flank: inset, then pushed 1 in (a grip panel)
        gun_cam(h, 0.9, 0.0, 220.0, Vec3::new(-40.0, 30.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let p3 = Vec3::new(-49.0, y0 - 30.0, 12.0);
        h.click(h.screen_of(p3));
        eprintln!("    grip flank picked {}", h.st.face_sel.len());
        h.key(egui::Key::I);
        log.note(h, "I: inset on the grip's flank", "");
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(h.screen_of(p3));
        h.hold(Modifiers::SHIFT);
        h.drag(h.screen_of(p3), h.screen_of(p3 - Vec3::Z * 1.0), 10, true);
        h.hold(Modifiers::NONE);
        log.note(h, "Shift + drag: the panel pushed 1 in", "23c-grip-panel");
        // 19d. the receiver's front upright edge chamfered
        gun_cam(h, 0.8, 0.2, 240.0, Vec3::new(40.0, 60.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        h.click(w(h, 60.0, y0 + 8.0, 12.0));
        eprintln!("    front edge picked {}", h.st.edge_sel.len());
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::B);
        h.hold(Modifiers::NONE);
        log.note(h, "the receiver's front upright edge, Ctrl + B", "23d-front-chamfer");
        // 19e. the barrel's side: inset (a band), pulled 1.5 out (a ring)
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let n = Vec3::new(0.0, 0.5f32.sqrt(), 0.5f32.sqrt());
        let pb = Vec3::new(60.0 + bl * 0.5, yc, 0.0) + n * 8.0;
        h.click(h.screen_of(pb));
        eprintln!("    barrel side picked {}", h.st.face_sel.len());
        h.key(egui::Key::I);
        log.note(h, "I: inset on the barrel's side", "");
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(h.screen_of(pb));
        h.hold(Modifiers::SHIFT);
        h.drag(h.screen_of(pb), h.screen_of(pb + n * 1.5), 10, true);
        h.hold(Modifiers::NONE);
        log.note(h, "Shift + drag: the band pulled 1.5 out (a ring on the barrel)", "23e-barrel-ring");
        // 19f. Object mode: the first vent moved 3 along X by its gizmo (Array and Mirror follow)
        gun_cam(h, 0.25, 0.15, 260.0, Vec3::new(20.0, 60.0, 0.0));
        h.key(egui::Key::Escape);
        h.key(egui::Key::F8);
        // (a double-click enters the Object, then a click takes the vent alone)
        let vp = w(h, 18.0, yc + 3.0, 10.0);
        h.click(vp);
        h.click(vp);
        h.steps(2);
        h.click(vp);
        eprintln!("    vent click: selection {:?}", h.st.selection.iter().filter_map(|id| h.st.doc.feature(*id).map(|f| f.name.clone())).collect::<Vec<_>>());
        h.key(egui::Key::W);
        let t0 = Instant::now();
        let hot = user_arrow(h, Vec3::X, 3.0);
        let drag_ms = t0.elapsed().as_secs_f64() * 1e3;
        log.note(h, &format!("W, X arrow on what the vent's wall gave: moved 3 (arrow: {hot}, the drag's 12 steps {drag_ms:.0} ms)"), "23f-vent-moved");
    }
    if upto(19) {
        // 19. undo six times, redo six times
        let before = serde_json::to_string(&h.st.doc).unwrap_or_default();
        h.hold(Modifiers::CTRL);
        for _ in 0..6 {
            h.key(egui::Key::Z);
        }
        h.hold(Modifiers::NONE);
        log.note(h, "Ctrl + Z six times", "24-undone");
        h.hold(Modifiers::CTRL);
        for _ in 0..6 {
            h.key(egui::Key::Y);
        }
        h.hold(Modifiers::NONE);
        let same = serde_json::to_string(&h.st.doc).unwrap_or_default() == before;
        log.note(h, &format!("Ctrl + Y six times: the same document {same}"), "");
    }
    h.key(egui::Key::Escape);
    h.key(egui::Key::F8);
    h.key(egui::Key::Q);
    gun_cam(h, 0.65, 0.3, 330.0, Vec3::new(10.0, 45.0, 0.0));
    // a click on empty space: nothing selected
    h.click(pos2(700.0, 700.0));
    h.steps(2);
    h.shot("gun/25-final-front");
    gun_cam(h, 0.65 + std::f32::consts::PI, 0.3, 330.0, Vec3::new(10.0, 45.0, 0.0));
    h.shot("gun/26-final-back");
    gun_cam(h, -0.5, -0.4, 330.0, Vec3::new(10.0, 45.0, 0.0));
    h.shot("gun/27-final-below");
    for f in &h.st.doc.features {
        eprintln!("    {} ({})", f.name, f.kind_label());
    }
    eprintln!("  gun: {} gestures, {} with a problem", log.lines.len(), log.problems);
    std::fs::write(format!("{}/gun.txt", h.out), log.lines.join("\n") + "\n").ok();
    if let Ok(path) = std::env::var("FORME_SAVE") {
        std::fs::write(path, serde_json::to_string_pretty(&h.st.doc).unwrap_or_default()).ok();
    }
}

/// Forme Poly's stress model made in NURBS (Romain 3 déc.: "reproduire
/// exactement le même objet et voir comment les Fillet gère cette
/// situation… un point de capture référence"): a block 80 × 30 × 50, six
/// holes of growing radius on a slant, a slot along X through four of
/// them (the sixth hole tangent to its wall), a boss sunk in the top.
fn poly_ref_doc(shift6: f64) -> (Doc, Vec<u32>) {
    let mut d = Doc::default();
    let up = DQuat::IDENTITY;
    let mut ids = vec![named(&mut d, Op::Add, Prim::Box { x: 80.0, y: 30.0, z: 50.0 }, DVec3::ZERO, up, "Block")];
    for i in 0..6 {
        let x = -30.0 + i as f64 * 12.0;
        ids.push(named(&mut d, Op::Carve, Prim::Cylinder { radius: 4.0 + i as f64 * 0.5, height: 40.0 }, DVec3::new(x, -5.0, (i as f64 - 2.5) * 5.0 + if i == 5 { shift6 } else { 0.0 }), up, &format!("Hole {}", i + 1)));
    }
    ids.push(named(&mut d, Op::Carve, Prim::Box { x: 100.0, y: 12.0, z: 12.0 }, DVec3::new(0.0, 24.0, 0.0), up, "Slot"));
    ids.push(named(&mut d, Op::Add, Prim::Cylinder { radius: 10.0, height: 12.0 }, DVec3::new(25.0, 26.0, -10.0), up, "Boss"));
    (d, ids)
}

/// The model's edges a test picks: `seams` between faces of two features
/// (the booleans' seams; `of`: only that feature's), else every edge
/// between two faces that are not `skip`'s (the hard edges left).
fn poly_ref_edges(h: &Harness, seams: bool, of: Option<u32>, skip: &[u32]) -> Vec<EdgeRef> {
    poly_ref_edges_off(h, seams, of, skip, &[])
}

/// The same, less the edges ending within 0.3 mm of a point of `avoid`.
fn poly_ref_edges_off(h: &Harness, seams: bool, of: Option<u32>, skip: &[u32], avoid: &[Vec3]) -> Vec<EdgeRef> {
    let Some(m) = h.st.model.as_ref() else { return vec![] };
    let tag = |i: i32| m.faces.get(i as usize).and_then(|f| f.tag);
    let mut out = vec![];
    for e in &m.edges {
        if e.seam || e.pts.is_empty() || e.faces[0] == e.faces[1] {
            continue;
        }
        let (Some(a), Some(b)) = (tag(e.faces[0]), tag(e.faces[1])) else { continue };
        if skip.contains(&a.feature) || skip.contains(&b.feature) {
            continue;
        }
        let ends = [e.pts[0], e.pts[e.pts.len() - 1]];
        if avoid.iter().any(|q| ends.iter().any(|p| (Vec3::from(*p) - *q).length() < 0.3)) {
            continue;
        }
        let two = a.feature != b.feature;
        let take = if seams { two && of.map(|t| a.feature == t || b.feature == t).unwrap_or(true) } else { true };
        if take {
            let p = e.pts[e.pts.len() / 2];
            out.push(EdgeRef { faces: [a.pack(), b.pack()], at: DVec3::new(p[0] as f64, p[1] as f64, p[2] as f64) });
        }
    }
    out
}

/// Waits for the kernel (fillet searches may take long), also after the
/// app took a smaller size from its limits.
fn poly_ref_wait(h: &mut Harness) {
    for _ in 0..3 {
        let end = Instant::now() + Duration::from_secs(240);
        while Instant::now() < end {
            h.step();
            if !h.st.building() && h.st.cam_anim.is_none() {
                break;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        h.steps(4);
        if !h.st.building() {
            break;
        }
    }
}

fn poly_ref_note(h: &mut Harness, log: &mut Vec<String>, label: &str, rounds: &[(u32, f64)], t0: Instant, shot: &str) {
    let wall = t0.elapsed().as_secs_f64();
    let m = h.st.model.as_ref();
    let errs = m.map(|m| m.errors.clone()).unwrap_or_default();
    let mut made = String::new();
    for &(id, asked) in rounds {
        let f = h.st.doc.feature(id);
        let (size, n) = f.and_then(|f| f.round.as_ref()).map(|r| (r.size, r.edges.len())).unwrap_or((0.0, 0));
        let faces = m.map(|m| m.faces.iter().filter(|f| f.tag.map(|t| t.feature == id).unwrap_or(false)).count()).unwrap_or(0);
        made += &format!(" [{} edges asked {asked} made {size:.2}, {faces} fillet faces]", n);
    }
    let line = format!("{label}: {:.1} s, kernel {:.0} ms, {} faces, {} edges, {} triangles{made}, toast {:?}, {} errors {:?}", wall, m.map_or(0.0, |m| m.ms), m.map_or(0, |m| m.faces.len()), m.map_or(0, |m| m.edges.len()), m.map_or(0, |m| m.triangles.len()), h.st.toast.as_ref().map(|t| t.text.clone()), errs.len(), errs);
    eprintln!("  {line}");
    log.push(line);
    for (name, target, dist, yaw, pitch) in [("", Vec3::new(0.0, 15.0, 0.0), 0.0, 0.5, 0.6), ("-holes", Vec3::new(6.0, 28.0, 2.0), 70.0, 0.5, 0.8), ("-tangent", Vec3::new(28.0, 27.0, 8.0), 45.0, 0.5, 0.75), ("-boss", Vec3::new(22.0, 28.0, -6.0), 70.0, 2.2, 0.6)] {
        if dist > 0.0 {
            gun_cam(h, yaw, pitch, dist, target);
        } else {
            h.st.frame_all();
            poly_ref_wait(h);
            h.st.camera.yaw = yaw;
            h.st.camera.pitch = pitch;
            h.steps(3);
        }
        h.shot(&format!("polyref/{shot}{name}"));
    }
}

fn poly_ref(h: &mut Harness) {
    let mut log: Vec<String> = vec![];
    let (base, ids) = poly_ref_doc(0.0);
    let fresh = |h: &mut Harness| {
        h.reset(base.clone(), "Poly ref");
        poly_ref_wait(h);
        h.st.selection.clear();
    };
    let want = std::env::var("FORME_POLYREF").unwrap_or_default();
    let on = |k: &str| want.is_empty() || want.split(',').any(|w| w == k);
    let t0 = Instant::now();
    fresh(h);
    poly_ref_note(h, &mut log, "the part, sharp", &[], t0, "00-sharp");
    let seams = poly_ref_edges(h, true, None, &[]);
    eprintln!("  {} seam edges", seams.len());
    // every seam in one fillet, three sizes
    for (k, size) in [("s1", 1.0), ("s2", 2.0), ("s3", 2.87)] {
        if !on(k) {
            continue;
        }
        fresh(h);
        let e = seams.clone();
        let t0 = Instant::now();
        let mut id = 0;
        h.st.edit("Fillet", |d| id = d.add_round(size, false, e));
        poly_ref_wait(h);
        h.st.selection.clear();
        poly_ref_note(h, &mut log, &format!("every seam in one fillet, {size} mm"), &[(id, size)], t0, &format!("seams-{k}"));
        if k == "s2" && on("hard") {
            // the hard edges left, a second fillet on top
            let e = poly_ref_edges(h, false, None, &[id]);
            let t0 = Instant::now();
            let mut id2 = 0;
            h.st.edit("Fillet", |d| id2 = d.add_round(2.0, false, e));
            poly_ref_wait(h);
            h.st.selection.clear();
            poly_ref_note(h, &mut log, "then the hard edges left, 2 mm", &[(id, size), (id2, 2.0)], t0, "seams-s2-hard");
        }
    }
    // every seam but those ending where the sixth hole touches the slot's wall
    if on("skip") {
        for size in [1.0, 2.0] {
            fresh(h);
            let e = poly_ref_edges_off(h, true, None, &[], &[Vec3::new(30.0, 24.0, 6.0), Vec3::new(30.0, 30.0, 6.0)]);
            let t0 = Instant::now();
            let mut id = 0;
            h.st.edit("Fillet", |d| id = d.add_round(size, false, e));
            poly_ref_wait(h);
            h.st.selection.clear();
            poly_ref_note(h, &mut log, &format!("every seam but the tangent point's, {size} mm"), &[(id, size)], t0, &format!("skip-{size}"));
        }
    }
    // the sixth hole 1 mm clear of the slot's wall (no tangent contact), then 1 mm into it
    for (k, shift) in [("clear", 1.0), ("into", -1.0)] {
        if !on(k) {
            continue;
        }
        let (doc, cut) = poly_ref_doc(shift);
        for size in [1.0, 2.0] {
            h.reset(doc.clone(), "Poly ref");
            poly_ref_wait(h);
            let e = poly_ref_edges(h, true, None, &[]);
            let t0 = Instant::now();
            let mut id = 0;
            h.st.edit("Fillet", |d| id = d.add_round(size, false, e));
            poly_ref_wait(h);
            h.st.selection.clear();
            poly_ref_note(h, &mut log, &format!("hole 6 {k} of the wall by 1 mm: every seam in one fillet, {size} mm"), &[(id, size)], t0, &format!("{k}-{size}"));
        }
        // one fillet per cutter
        h.reset(doc.clone(), "Poly ref");
        poly_ref_wait(h);
        let t0 = Instant::now();
        let mut rounds: Vec<(u32, f64)> = vec![];
        for &t in &cut[1..] {
            let e = poly_ref_edges(h, true, Some(t), &rounds.iter().map(|r| r.0).collect::<Vec<_>>());
            if e.is_empty() {
                continue;
            }
            let mut id = 0;
            h.st.edit("Fillet", |d| id = d.add_round(2.0, false, e));
            poly_ref_wait(h);
            rounds.push((id, 2.0));
            let m = h.st.model.as_ref();
            eprintln!("    after {}: made {:.2}, errors {:?}", h.st.doc.feature(t).map(|f| f.name.clone()).unwrap_or_default(), h.st.doc.feature(id).and_then(|f| f.round.as_ref()).map(|r| r.size).unwrap_or(0.0), m.map(|m| m.errors.clone()).unwrap_or_default());
        }
        h.st.selection.clear();
        poly_ref_note(h, &mut log, &format!("hole 6 {k} of the wall: one fillet per cutter, 2 mm each"), &rounds, t0, &format!("{k}-each"));
    }
    // one fillet per cutter, as a user would: each hole's rims, the slot's, the boss's
    if on("each") {
        fresh(h);
        let t0 = Instant::now();
        let mut rounds = vec![];
        for &t in &ids[1..] {
            let e = poly_ref_edges(h, true, Some(t), &rounds.iter().map(|r: &(u32, f64)| r.0).collect::<Vec<_>>());
            if e.is_empty() {
                continue;
            }
            let mut id = 0;
            h.st.edit("Fillet", |d| id = d.add_round(2.0, false, e));
            poly_ref_wait(h);
            rounds.push((id, 2.0));
            let m = h.st.model.as_ref();
            eprintln!("    after {}: made {:.2}, errors {:?}", h.st.doc.feature(t).map(|f| f.name.clone()).unwrap_or_default(), h.st.doc.feature(id).and_then(|f| f.round.as_ref()).map(|r| r.size).unwrap_or(0.0), m.map(|m| m.errors.clone()).unwrap_or_default());
        }
        h.st.selection.clear();
        poly_ref_note(h, &mut log, "one fillet per cutter, 2 mm each", &rounds, t0, "each");
    }
    std::fs::write(format!("{}/polyref.txt", h.out), log.join("\n") + "\n").ok();
    if let Ok(p) = std::env::var("FORME_SAVE") {
        std::fs::write(p, serde_json::to_string(&h.st.doc).unwrap_or_default()).ok();
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(|a| a == "--serve").unwrap_or(false) {
        serve(args.get(1).map(|s| s.as_str()));
        return;
    }
    let out = args.first().cloned().unwrap_or_else(|| "shots".into());
    let only: Vec<String> = args.iter().skip(1).cloned().collect();
    let want = |name: &str| only.is_empty() || only.iter().any(|o| name.starts_with(o.as_str()));
    let mut h = Harness::new(&out);

    if only.iter().any(|o| o == "polyref") {
        poly_ref(&mut h);
        return;
    }
    if want("multi") {
        multi(&mut h);
    }
    if want("sdf") {
        sdf_tab(&mut h);
    }
    if want("sdf-cube") {
        sdf_cube(&mut h);
    }
    if want("sdf7") {
        sdf_7dec(&mut h);
    }
    if want("sdf-cyl") {
        sdf_cyl(&mut h);
    }
    if want("sdf-rep") {
        sdf_rep(&mut h);
    }
    if want("sdf-stress") {
        sdf_stress(&mut h);
    }
    if want("sdf-perf") {
        sdf_perf(&mut h);
    }
    if want("sdf-car") {
        sdf_car(&mut h);
    }
    if want("nurbs-car") {
        nurbs_car(&mut h);
    }
    if want("sdf-pop") {
        sdf_pop(&mut h);
    }
    if want("sdf-profile") {
        sdf_profile_scn(&mut h);
    }
    if want("sdf-poly") {
        sdf_poly_scn(&mut h);
    }
    if want("sdf-multi") {
        sdf_multi_scn(&mut h);
    }
    if want("sdf-scan") {
        sdf_scan(&mut h);
    }
    if want("sdf-knife") {
        sdf_knife(&mut h);
    }
    if want("sdfx") {
        sdf_more(&mut h);
    }
    if want("commonm") {
        common_meshes(&mut h);
    }
    if want("common-") || only.iter().any(|o| o == "common") {
        common_base(&mut h);
    }
    if want("pgun") {
        pgun(&mut h);
    }
    if want("fpoly") {
        fpoly_tab(&mut h);
    }
    if want("ptools") {
        poly_tools(&mut h);
    }
    if want("pmaya") {
        poly_maya(&mut h);
    }
    if want("phist") {
        poly_history(&mut h);
    }
    if want("popen") {
        poly_open(&mut h);
    }
    if want("p5tools") {
        poly_five(&mut h);
    }
    if want("p6list") {
        poly_six(&mut h);
    }
    if want("p6b") {
        poly_six_b(&mut h);
    }
    if want("pbevel") {
        poly_bevel(&mut h);
    }
    if want("pcut") {
        poly_cut(&mut h);
    }
    if want("buildup") {
        buildup(&mut h);
    }
    if want("pangle") {
        poly_angle(&mut h);
    }
    if want("tabanim") {
        tab_anim(&mut h);
    }
    if want("lsurf") {
        linked(&mut h);
    }
    if want("lsurfx") {
        linked_complex(&mut h);
    }
    if want("lobj") {
        linked_objects(&mut h);
    }

    if want("empty") {
        h.reset(Doc::default(), "Untitled");
        h.shot("zero-empty");
    }

    if want("part") {
        h.reset(test_part(), "Test part");
        h.shot("zero-part");
        // pre-selection, then selection by a click on the block's front face
        let front = h.screen_of(Vec3::new(14.0, 6.0, 15.0));
        h.move_to(front);
        h.steps(2);
        h.shot("zero-part-hover");
        h.click(front);
        h.settle();
        h.shot("zero-part-select");
        // the hole's far wall, seen through its opening: selects the hole
        // (a cutter, shown by its outline)
        h.st.selection.clear();
        let wall = h.screen_of(Vec3::new(-13.5, 17.0, -3.5));
        h.click(wall);
        h.steps(2);
        h.shot("zero-part-select-hole");
    }

    if want("move") {
        h.reset(test_part(), "Test part");
        // select the boss, drag its X arrow: the kernel rebuilds live
        let boss = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
        h.click(boss);
        h.steps(2);
        let pivot = h.st.pivot().unwrap();
        let v = h.st.view();
        let k = v.pixel_size_at((pivot.as_vec3() - v.eye).length()) * 78.0;
        let tip = h.screen_of(pivot.as_vec3() + Vec3::X * k * 0.7);
        let to = h.screen_of(pivot.as_vec3() + Vec3::new(-14.0, 0.0, 0.0) + Vec3::X * k * 0.7);
        h.move_to(tip);
        h.steps(2);
        h.shot("zero-move-1-hot");
        h.drag(tip, to, 12, false);
        h.settle();
        h.shot("zero-move-2-live");
        h.press(to, false);
        h.settle();
        h.shot("zero-move-3-done");
        eprintln!("boss now at {:?}", h.st.doc.features[2].origin);
    }

    if want("create") {
        h.reset(test_part(), "Test part");
        // a box on the block's top face, Add: base, then height
        h.st.tool = Tool::Create(PrimKind::Box);
        let a = h.screen_of(Vec3::new(-16.0, 20.0, -12.0));
        let b = h.screen_of(Vec3::new(-6.0, 20.0, -4.0));
        h.move_to(a);
        h.steps(2);
        h.shot("zero-create-1-armed");
        h.drag(a, b, 10, true);
        h.settle();
        h.shot("zero-create-2-base");
        let up = h.screen_of(Vec3::new(-11.0, 32.0, -8.0));
        h.move_to(up);
        h.settle();
        h.shot("zero-create-3-height");
        h.click(up);
        h.settle();
        h.shot("zero-create-4-done");
        // a cylinder in Carve, into the block's front face
        h.st.mode = Op::Carve;
        h.st.tool = Tool::Create(PrimKind::Cylinder);
        let c = h.screen_of(Vec3::new(12.0, 8.0, 15.0));
        let r = h.screen_of(Vec3::new(16.0, 8.0, 15.0));
        h.drag(c, r, 8, true);
        let down = h.screen_of(Vec3::new(12.0, 8.0, 5.0));
        h.move_to(down);
        h.settle();
        h.shot("zero-create-5-carve");
        h.click(down);
        h.settle();
        h.st.tool = Tool::Select;
        h.st.selection.clear();
        h.steps(2);
        h.shot("zero-create-6-done");
        for f in &h.st.doc.features {
            eprintln!("  {} {:?} {:?} at {:?}", f.name, f.op, f.prim, f.origin);
        }
    }

    if want("quick") {
        // quick creation: the tool's key twice, then stacked, then drilled
        h.reset(Doc::default(), "Quick");
        h.key(egui::Key::B);
        h.key(egui::Key::B);
        h.key(egui::Key::C);
        h.key(egui::Key::C);
        h.settle();
        h.st.frame_all();
        h.steps(2);
        h.shot("zero-quick-1-stacked");
        // Carve for new shapes (X would also switch the selected cylinder)
        h.st.mode = Op::Carve;
        h.hold(Modifiers::SHIFT);
        h.key(egui::Key::C);
        h.hold(Modifiers::NONE);
        h.settle();
        h.shot("zero-quick-2-drilled");
        for f in &h.st.doc.features {
            eprintln!("  {} {:?} {:?} at {:?}", f.name, f.op, f.prim, f.origin);
        }
        // materials: orange cube, steel cylinder, the section open
        let ids: Vec<u32> = h.st.doc.features.iter().map(|f| f.id).collect();
        h.st.selection = vec![ids[0]];
        h.st.set_material(2);
        h.st.selection = vec![ids[1]];
        h.st.set_material(4);
        h.ctx.data_mut(|d| d.insert_temp(egui::Id::new("material-open"), true));
        h.settle();
        h.shot("zero-quick-3-materials");
    }

    if want("sketch") {
        // the Sketch tool (L): an outline on the ground, Add, then one on the
        // block's front face, Carve
        h.reset(test_part(), "Test part");
        h.st.camera.frame(Vec3::new(-60.0, 0.0, -20.0), Vec3::new(25.0, 25.0, 35.0));
        h.steps(2);
        h.key(egui::Key::L);
        let view = h.st.view();
        let at = move |w: Vec3| {
            let p = view.project(w).expect("in front");
            pos2(p[0], p[1])
        };
        let g = |x: f32, z: f32| at(Vec3::new(x, 0.0, z));
        let (p0, p1, p2, p3, p4) = (g(-55.0, 30.0), g(-30.0, 30.0), g(-30.0, 20.0), g(-42.0, 12.0), g(-55.0, 12.0));
        h.click(p0);
        h.click(p1);
        h.click(p2);
        // a curve point: pressed, then dragged out
        h.drag(g(-40.0, 18.0), p3, 8, true);
        h.click(p4);
        h.move_to(g(-50.0, 22.0));
        h.steps(2);
        h.shot("zero-sketch-1-outline");
        // closing on the first point: on to the height
        h.move_to(p0);
        h.steps(2);
        h.shot("zero-sketch-2-close");
        h.click(p0);
        let up = at(Vec3::new(-42.0, 12.0, 21.0));
        h.move_to(up);
        h.settle();
        h.shot("zero-sketch-3-height");
        h.click(up);
        h.settle();
        // a D-shaped pocket in the block's front face, Carve
        h.st.mode = Op::Carve;
        let f = |x: f32, y: f32| at(Vec3::new(x, y, 15.0));
        let (a0, a1, a2, a3) = (f(-17.0, 3.0), f(-7.0, 3.0), f(-7.0, 13.0), f(-17.0, 13.0));
        h.click(a0);
        h.click(a1);
        h.drag(f(-6.0, 8.0), f(-3.0, 8.0), 6, true);
        h.click(a2);
        h.click(a3);
        h.click(a0);
        let inside = at(Vec3::new(-12.0, 8.0, 7.0));
        h.move_to(inside);
        h.settle();
        h.shot("zero-sketch-4-pocket");
        h.click(inside);
        h.settle();
        h.st.tool = Tool::Select;
        h.st.selection.clear();
        h.steps(2);
        h.shot("zero-sketch-5-done");
        for f in &h.st.doc.features {
            eprintln!("  {} {:?} {:?} at {:?} {:?}", f.name, f.op, f.prim, f.origin, f.profile.as_ref().map(|p| p.points.len()));
        }
    }

    if want("edges") {
        // the test part, with a smaller boss clear of the slot
        let mut d = test_part();
        if let Some(b) = d.features.iter_mut().find(|f| f.name == "Boss") {
            b.prim = Prim::Cylinder { radius: 4.0, height: 10.0 };
            b.origin = DVec3::new(12.0, 20.0, -4.0);
        }
        h.reset(d, "Test part");
        // Edges mode (2): the block's top front edge, right of the slot
        h.key(egui::Key::Num3);
        assert_eq!(h.st.sel_mode, SelMode::Edge);
        let e1 = h.screen_of(Vec3::new(12.0, 20.0, 15.0));
        h.move_to(e1);
        h.steps(2);
        h.shot("zero-edges-1-hover");
        h.click(e1);
        // Shift + click: the block's front right vertical edge
        h.hold(Modifiers::SHIFT);
        let e2 = h.screen_of(Vec3::new(20.0, 8.0, 15.0));
        h.click(e2);
        h.hold(Modifiers::NONE);
        h.move_to(h.screen_of(Vec3::new(0.0, 0.0, 40.0)));
        h.steps(2);
        eprintln!("picked {} edges", h.st.edge_sel.len());
        h.shot("zero-edges-2-picked");
        // a 2 mm fillet, as the inspector's "2" does
        h.st.set_round(2.0, false, true);
        h.st.end_live();
        h.settle();
        h.shot("zero-edges-3-fillet");
        // a click on the fillet's face selects it; Shift + click on the
        // boss's foot adds that edge to it
        let face = h.screen_of(Vec3::new(14.0, 19.4, 14.4));
        h.click(face);
        eprintln!("selected {:?}", h.st.selected_round().map(|f| f.name.clone()));
        h.hold(Modifiers::SHIFT);
        let foot = h.screen_of(Vec3::new(12.0, 20.0, 0.0));
        h.click(foot);
        h.hold(Modifiers::NONE);
        h.settle();
        h.shot("zero-edges-4-boss-foot");
        // as a chamfer
        h.st.set_round(1.5, true, true);
        h.st.end_live();
        h.settle();
        h.shot("zero-edges-5-chamfer");
        // the boss moved (Object mode): its foot is found again
        h.st.set_round(2.0, false, true);
        h.st.end_live();
        h.key(egui::Key::Q);
        let boss = h.st.doc.features.iter().find(|f| f.name == "Boss").map(|f| f.id).unwrap();
        h.st.selection = vec![boss];
        h.st.edit("Move", |d| d.feature_mut(boss).unwrap().origin.z = 3.0);
        h.st.selection.clear();
        h.settle();
        h.shot("zero-edges-6-moved");
        // too big: it stops at the largest size OpenCascade can make
        let r = h.st.doc.features.iter().find(|f| f.round.is_some()).map(|f| f.id).unwrap();
        h.st.selection = vec![r];
        h.st.set_round(14.0, false, true);
        h.st.end_live();
        h.settle();
        h.settle();
        h.shot("zero-edges-7-too-big");
        for f in &h.st.doc.features {
            eprintln!("  {} {:?}", f.name, f.round);
        }
    }

    if want("faces") {
        // the component modes (Face, 3) and the Inset / Extrude tools on the
        // test part
        h.reset(test_part(), "Test part");
        h.key(egui::Key::Num4);
        assert_eq!(h.st.sel_mode, SelMode::Face);
        // the block's front face (it has the slot's notch at the top)
        let front = h.screen_of(Vec3::new(-12.0, 7.0, 15.0));
        h.move_to(front);
        h.steps(2);
        h.shot("zero-faces-1-hover");
        h.click(front);
        h.move_to(front + egui::vec2(0.0, 2.0));
        h.steps(2);
        eprintln!("picked {} faces", h.st.face_sel.len());
        h.shot("zero-faces-2-picked");
        // I: a 2 mm inset at once, its dot and its arrow on screen
        h.key(egui::Key::I);
        h.settle();
        let hs = h.st.push_handles().expect("inset handles");
        let (_, w, knob) = hs.inset.expect("inset dot");
        h.move_to(h.screen_of(knob.as_vec3()));
        h.steps(2);
        h.shot("zero-faces-3-inset");
        // the dot dragged 1 mm further in: 3 mm
        h.drag(h.screen_of(knob.as_vec3()), h.screen_of((knob + w).as_vec3()), 8, true);
        h.settle();
        let hs = h.st.push_handles().expect("inset handles");
        // the arrow dragged 4 mm in: a pocket
        let grab = hs.base + (hs.tip - hs.base) * 0.6;
        let to = grab - hs.n * 4.0;
        h.drag(h.screen_of(grab.as_vec3()), h.screen_of(to.as_vec3()), 8, false);
        h.settle();
        h.shot("zero-faces-4-pocket");
        h.press(h.screen_of(to.as_vec3()), false);
        h.steps(2);
        h.settle();
        h.move_to(h.screen_of(Vec3::new(0.0, -10.0, 40.0)));
        h.steps(2);
        let made = h.st.doc.features.iter().filter_map(|f| f.push.as_ref().map(|p| (f.name.clone(), p.inset, p.depth))).collect::<Vec<_>>();
        eprintln!("made {made:?}");
        h.shot("zero-faces-5-done");
        // E, then a press on the block's left top face (it has the hole) and
        // a drag up: 6 mm
        h.key(egui::Key::E);
        let top = DVec3::new(-16.0, 20.0, 10.0);
        let a = h.screen_of(top.as_vec3());
        let b = h.screen_of((top + DVec3::Y * 6.0).as_vec3());
        h.move_to(a);
        h.steps(2);
        h.shot("zero-faces-6-extrude-armed");
        h.drag(a, b, 8, false);
        h.settle();
        h.shot("zero-faces-7-extrude-drag");
        h.press(b, false);
        h.steps(2);
        h.settle();
        h.move_to(h.screen_of(Vec3::new(0.0, -10.0, 40.0)));
        h.steps(2);
        h.shot("zero-faces-8-extruded");
        // the inset raised instead of sunk, from the panel
        let inset = h.st.doc.features.iter().find(|f| f.name == "Inset").map(|f| f.id).unwrap();
        h.st.set_sel_mode(SelMode::Face);
        h.st.selection = vec![inset];
        h.st.set_push(3.0, 2.0, true);
        h.st.end_live();
        h.settle();
        h.shot("zero-faces-9-raised");
        // Vertex mode (1): the corners, one under the pointer
        h.key(egui::Key::Num2);
        h.move_to(h.screen_of(Vec3::new(20.0, 20.0, 15.0)));
        h.steps(2);
        h.shot("zero-faces-10-vertex");
        h.key(egui::Key::Num1);
        assert_eq!(h.st.sel_mode, SelMode::Object);
    }

    if want("blend") {
        // three fillets (3, 3 and 6 mm) made one after the other on the
        // three edges of a block's corner: open (each on its own), then
        // blended
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mk = |blend: bool| {
            let mut d = Doc::default();
            let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
            d.feature_mut(b).unwrap().name = "Block".into();
            let edges = [(2u16, 4u16, DVec3::new(0.0, 20.0, 15.0), 3.0), (0, 4, DVec3::new(20.0, 10.0, 15.0), 3.0), (2, 0, DVec3::new(20.0, 20.0, 0.0), 6.0)];
            for (a, c, at, size) in edges {
                let r = d.add_round(size, false, vec![EdgeRef { faces: [tag(b, a), tag(b, c)], at }]);
                d.feature_mut(r).unwrap().round.as_mut().unwrap().blend = blend;
            }
            d
        };
        for (blend, name) in [(false, "zero-blend-1-open"), (true, "zero-blend-2-blended")] {
            let d = mk(blend);
            let last = d.features.last().unwrap().id;
            h.reset(d, "Corner");
            h.st.camera.frame(Vec3::new(5.0, 5.0, 0.0), Vec3::new(25.0, 22.0, 18.0));
            h.st.selection = vec![last];
            h.steps(2);
            h.settle();
            h.shot(name);
        }
    }

    if want("remesh") {
        // the « Export converter » (field-aligned remesh), its own view
        // apart from the face-by-face Quads view
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut d = test_part();
        let block = d.features.iter().find(|f| f.name == "Block").map(|f| f.id).unwrap();
        d.add_round(3.0, false, vec![EdgeRef { faces: [tag(block, 0), tag(block, 4)], at: DVec3::new(20.0, 10.0, 15.0) }]);
        h.reset(d, "Remesh part");
        h.st.set_remesh_view(true);
        h.settle();
        let t0 = std::time::Instant::now();
        while h.st.remeshing() && t0.elapsed().as_secs() < 120 {
            std::thread::sleep(Duration::from_millis(50));
            h.steps(1);
        }
        h.steps(2);
        match h.st.remesh.as_ref().map(|r| (&r.result, r.ms)) {
            Some((Ok((q, rep)), ms)) => eprintln!("  remesh {} quads, quad {:.2} mm, {:.0} ms, closed {}", q.quads.len(), rep.quad_size, ms, nurbs_kernel::remesh::is_closed(q)),
            Some((Err(e), _)) => eprintln!("  remesh failed: {e}"),
            None => eprintln!("  no remesh"),
        }
        h.shot("zero-remesh-1");
        std::env::set_var("FORME_DOCS", &out);
        h.st.export_obj();
        h.steps(1);
        // the Quads view turns it off: the two stay apart
        h.st.set_quads_view(true);
        h.settle();
        eprintln!("  quads view: remesh_on {} quads {}", h.st.remesh_on, h.st.quad_mesh().map(|q| q.quads.len()).unwrap_or(0));
        h.shot("zero-remesh-2-faces-view");
    }

    if want("quads") {
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        // a 20 mm cube, its top front edge filleted at 4 mm
        let mut d = Doc::default();
        let c = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(c).unwrap().name = "Cube".into();
        d.add_round(4.0, false, vec![EdgeRef { faces: [tag(c, 2), tag(c, 4)], at: DVec3::new(0.0, 20.0, 10.0) }]);
        h.reset(d, "Cube one fillet");
        h.shot("zero-quads-0-off");
        h.st.quads = true;
        h.steps(2);
        h.settle();
        h.shot("zero-quads-1-one-fillet");
        std::env::set_var("FORME_DOCS", &out);
        h.st.export_obj();
        h.steps(1);
        h.shot("zero-quads-2-exported");

        // the four upright edges filleted
        let mut d = Doc::default();
        let c = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(c).unwrap().name = "Cube".into();
        let ups = [(0u16, 4u16, 10.0, 10.0), (0, 5, 10.0, -10.0), (1, 4, -10.0, 10.0), (1, 5, -10.0, -10.0)];
        d.add_round(4.0, false, ups.iter().map(|(a, b, x, z)| EdgeRef { faces: [tag(c, *a), tag(c, *b)], at: DVec3::new(*x, 10.0, *z) }).collect());
        h.reset(d, "Cube four fillets");
        h.st.quads = true;
        h.steps(2);
        h.settle();
        h.shot("zero-quads-3-four-fillets");
        h.st.export_obj();

        // the test part with a fillet: every face in quads (the faces with
        // holes too)
        let mut d = test_part();
        let block = d.features.iter().find(|f| f.name == "Block").map(|f| f.id).unwrap();
        d.add_round(3.0, false, vec![EdgeRef { faces: [tag(block, 0), tag(block, 4)], at: DVec3::new(20.0, 10.0, 15.0) }]);
        h.reset(d, "Test part");
        h.st.quads = true;
        h.steps(2);
        h.settle();
        h.shot("zero-quads-4-part");
        h.st.export_obj();
    }

    if want("quads-corner") {
        // fillets meeting in corners: three edges of a 20 mm cube's corner
        // in one fillet (a sphere's eighth closes it), then every edge
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let cases: [(&str, f64, bool); 5] = [("corner-r2", 2.0, false), ("corner-r4", 4.0, false), ("corner-r8", 8.0, false), ("all-r4", 4.0, true), ("all-r8", 8.0, true)];
        for (name, r, all) in cases {
            let mut d = Doc::default();
            let c = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
            d.feature_mut(c).unwrap().name = "Cube".into();
            let mut edges = vec![];
            for (a, b, at) in [(2u16, 4u16, DVec3::new(0.0, 20.0, 10.0)), (0, 4, DVec3::new(10.0, 10.0, 10.0)), (0, 2, DVec3::new(10.0, 20.0, 0.0))] {
                edges.push(EdgeRef { faces: [tag(c, a), tag(c, b)], at });
            }
            if all {
                edges.clear();
                for (x, sx) in [(0u16, 10.0), (1, -10.0)] {
                    for (z, sz) in [(4u16, 10.0), (5, -10.0)] {
                        edges.push(EdgeRef { faces: [tag(c, x), tag(c, z)], at: DVec3::new(sx, 10.0, sz) });
                    }
                    for (y, sy) in [(2u16, 20.0), (3, 0.0)] {
                        edges.push(EdgeRef { faces: [tag(c, x), tag(c, y)], at: DVec3::new(sx, sy, 0.0) });
                    }
                }
                for (z, sz) in [(4u16, 10.0), (5, -10.0)] {
                    for (y, sy) in [(2u16, 20.0), (3, 0.0)] {
                        edges.push(EdgeRef { faces: [tag(c, z), tag(c, y)], at: DVec3::new(0.0, sy, sz) });
                    }
                }
            }
            d.add_round(r, false, edges);
            h.reset(d, name);
            h.st.quads = true;
            h.st.camera.frame(Vec3::new(-6.0, 4.0, -6.0), Vec3::new(10.0, 20.0, 10.0));
            h.steps(2);
            h.settle();
            h.shot(&format!("zero-quads-{name}"));
            if let Some(q) = h.st.quad_mesh() {
                eprintln!("  {name}: {} quads, left out {:?}", q.quads.len(), q.skipped);
            }
        }
        // the test part, its front right corner rounded large (6 mm, three
        // edges in one fillet)
        let mut d = test_part();
        let block = d.features.iter().find(|f| f.name == "Block").map(|f| f.id).unwrap();
        let edges = [(2u16, 4u16, DVec3::new(12.0, 20.0, 15.0)), (0, 4, DVec3::new(20.0, 10.0, 15.0)), (0, 2, DVec3::new(20.0, 20.0, 0.0))];
        d.add_round(6.0, false, edges.iter().map(|(a, b, at)| EdgeRef { faces: [tag(block, *a), tag(block, *b)], at: *at }).collect());
        h.reset(d, "Test part, large fillet");
        h.st.quads = true;
        h.steps(2);
        h.settle();
        h.shot("zero-quads-part-large-fillet");
        if let Some(q) = h.st.quad_mesh() {
            eprintln!("  part-large-fillet: {} quads, left out {:?}", q.quads.len(), q.skipped);
        }
        std::env::set_var("FORME_DOCS", &out);
        h.st.export_obj();

        // a hole 1 mm from the edge of a plate
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 10.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, DVec3::new(14.0, -5.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Hole near an edge");
        h.st.quads = true;
        h.st.camera.frame(Vec3::new(-20.0, 0.0, -15.0), Vec3::new(20.0, 10.0, 15.0));
        h.steps(2);
        h.settle();
        h.shot("zero-quads-hole-edge");
    }

    if want("comp") {
        // component moves (Romain 18 nov.: "Manipulation de component"): a
        // face, an edge and a vertex of a block moved with the gizmo; then a
        // corner of a thin plate rounded (vertex fillet)
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(30.0, 30.0, 20.0));
        h.steps(2);
        // drags the gizmo's arrow `axis` by `mm`
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        // Face mode: the +X face, out 8 mm
        h.key(egui::Key::Num4);
        let side = h.screen_of(Vec3::new(20.0, 10.0, 5.0));
        h.click(side);
        h.move_to(side + egui::vec2(0.0, 2.0));
        h.steps(2);
        h.shot("zero-comp-1-face-picked");
        pull(&mut h, 0, 8.0);
        h.shot("zero-comp-2-face-moved");
        // Edge mode: the top front edge, up 6 mm (the top and the front tilt)
        h.key(egui::Key::Num3);
        let edge = h.screen_of(Vec3::new(0.0, 20.0, 15.0));
        h.click(edge);
        h.steps(2);
        pull(&mut h, 1, 6.0);
        h.shot("zero-comp-3-edge-moved");
        // Vertex mode: the front left top corner (raised with the edge), up
        // 8 mm more: the top and the left side bend
        h.key(egui::Key::Num2);
        let corner = h.screen_of(Vec3::new(-20.0, 26.0, 15.0));
        h.click(corner);
        h.steps(2);
        h.shot("zero-comp-4a-vertex-picked");
        pull(&mut h, 1, 8.0);
        h.shot("zero-comp-4-vertex-moved");
        let made = h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.delta))).collect::<Vec<_>>();
        eprintln!("  moves {made:?}, errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        h.st.quads = true;
        h.steps(2);
        h.settle();
        h.shot("zero-comp-5-quads");
        h.st.quads = false;

        // a thin plate: its front right corner rounded at 5 mm
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 3.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Plate");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(25.0, 10.0, 20.0));
        h.steps(2);
        h.key(egui::Key::Num2);
        let corner = h.screen_of(Vec3::new(20.0, 3.0, 15.0));
        h.click(corner);
        h.steps(2);
        h.shot("zero-comp-6-corner-picked");
        h.st.round_corners(5.0);
        h.st.end_live();
        h.settle();
        // two more corners, picked together
        h.click(h.screen_of(Vec3::new(-20.0, 3.0, 15.0)));
        h.hold(egui::Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 3.0, -15.0)));
        h.hold(egui::Modifiers::NONE);
        h.st.round_corners(8.0);
        h.st.end_live();
        h.settle();
        h.move_to(h.screen_of(Vec3::new(0.0, -10.0, 40.0)));
        h.steps(2);
        h.shot("zero-comp-7-corners-rounded");
        eprintln!("  plate: {:?}", h.st.doc.features.iter().map(|f| (f.name.clone(), f.round.as_ref().map(|r| (r.size, r.edges.len())))).collect::<Vec<_>>());

        // a sketch (an L outline, 6 mm high): corners cut in its outline,
        // fillets and a chamfer (Romain 18 nov.: "Bevel fillet sur un path")
        let mut d = Doc::default();
        let id = d.add(Op::Add, Prim::Profile { x: 40.0, y: 6.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(id).unwrap().profile = Some(nurbs_kernel::doc::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.0], [0.0, 0.0], [0.0, 0.5], [-0.5, 0.5]], smooth: vec![false; 6], corner: vec![], tension: vec![], open: false, spline: false });
        h.reset(d, "Sketch");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(25.0, 10.0, 20.0));
        h.steps(2);
        h.key(egui::Key::Num2);
        // local (x, z) = the points scaled; the top at y = 6
        let at = |x: f32, z: f32| Vec3::new(x, 6.0, z);
        h.click(h.screen_of(at(20.0, -15.0)));
        h.hold(egui::Modifiers::SHIFT);
        h.click(h.screen_of(at(-20.0, 15.0)));
        h.hold(egui::Modifiers::NONE);
        h.steps(2);
        h.shot("zero-comp-8-sketch-corners-picked");
        h.st.set_profile_corners(6.0, false, true);
        h.st.end_live();
        h.settle();
        // the inner corner rounded, the outer one beside it bevelled
        h.click(h.screen_of(at(0.0, 0.0)));
        h.st.set_profile_corners(4.0, false, true);
        h.st.end_live();
        h.settle();
        h.click(h.screen_of(at(20.0, 0.0)));
        h.st.set_profile_corners(3.0, true, true);
        h.st.end_live();
        h.settle();
        h.steps(2);
        h.shot("zero-comp-9-sketch-corners-cut");
        eprintln!("  sketch corners {:?}, errors {:?}", h.st.doc.feature(id).and_then(|f| f.profile.as_ref()).map(|p| p.corner.clone()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.st.quads = true;
        h.steps(2);
        h.settle();
        h.shot("zero-comp-10-sketch-quads");
        h.st.quads = false;
    }

    if want("path") {
        // the Path tool (P), Romain 18 nov.: "un path sans épaisseur": an
        // open path on the ground in front of the block (a curve point in
        // it), a closed one beside it, then fillets and a bevel on corners
        h.reset(test_part(), "Test part");
        h.st.camera.frame(Vec3::new(-60.0, 0.0, -20.0), Vec3::new(40.0, 25.0, 45.0));
        h.steps(2);
        h.key(egui::Key::P);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        h.click(g(&h, -35.0, 25.0));
        h.click(g(&h, -5.0, 25.0));
        h.click(g(&h, 5.0, 40.0));
        h.click(g(&h, 30.0, 40.0));
        h.drag(g(&h, 35.0, 30.0), g(&h, 40.0, 30.0), 8, true);
        h.click(g(&h, 30.0, 20.0));
        h.move_to(g(&h, 15.0, 15.0));
        h.steps(2);
        h.shot("zero-path-1-drawing");
        h.key(egui::Key::Enter);
        h.settle();
        h.shot("zero-path-2-open");
        // a closed one: back on its first point
        h.key(egui::Key::P);
        let first = g(&h, -55.0, -15.0);
        h.click(first);
        h.click(g(&h, -30.0, -15.0));
        h.click(g(&h, -30.0, 10.0));
        h.click(g(&h, -55.0, 10.0));
        h.move_to(first);
        h.steps(2);
        h.shot("zero-path-3-closing");
        h.click(first);
        h.settle();
        h.shot("zero-path-4-closed");
        for f in h.st.doc.features.iter().filter(|f| f.is_path()) {
            eprintln!("  {} {:?} open {:?} {:?}", f.name, f.prim, f.profile.as_ref().map(|p| p.open), f.profile.as_ref().map(|p| p.points.len()));
        }
        // Vertex mode: the open path's two sharp corners and a corner of
        // the closed one picked, rounded at 6 mm; then two more corners of
        // the closed one bevelled (the fourth is behind the block)
        h.st.camera.frame(Vec3::new(-58.0, 0.0, -17.0), Vec3::new(42.0, 0.0, 42.0));
        h.st.camera.pitch = 0.8;
        h.st.camera.target = Vec3::new(-8.0, 0.0, 12.0);
        h.st.camera.dist *= 0.62;
        h.steps(2);
        h.key(egui::Key::Num2);
        h.click(g(&h, -5.0, 25.0));
        h.hold(egui::Modifiers::SHIFT);
        h.click(g(&h, 5.0, 40.0));
        h.click(g(&h, -30.0, 10.0));
        h.hold(egui::Modifiers::NONE);
        h.steps(2);
        h.shot("zero-path-5-corners-picked");
        eprintln!("  picked corners {:?}", h.st.picked_profile_corners());
        h.st.set_profile_corners(6.0, false, true);
        h.st.end_live();
        h.settle();
        h.steps(2);
        h.shot("zero-path-6-filleted");
        h.click(g(&h, -55.0, -15.0));
        h.st.set_profile_corners(4.0, true, true);
        h.st.end_live();
        h.settle();
        h.click(g(&h, -55.0, 10.0));
        h.st.set_profile_corners(8.0, true, true);
        h.st.end_live();
        h.settle();
        h.steps(2);
        h.shot("zero-path-7-bevelled");
        for f in h.st.doc.features.iter().filter(|f| f.is_path()) {
            eprintln!("  {} corners {:?}", f.name, f.profile.as_ref().map(|p| p.corner.clone()));
        }
        // Object mode: a click on the open path selects it
        h.key(egui::Key::Num1);
        h.click(g(&h, -20.0, 25.0));
        h.steps(2);
        h.shot("zero-path-8-selected");
        eprintln!("  selected {:?}, model errors {:?}", h.st.selection, h.st.model.as_ref().map(|m| m.errors.clone()));
    }

    if want("pen") {
        // from Forme Rectify's Pen: Shift locks a side to 0°, 45°, 90°,
        // Ctrl + drag from a point placed sets its fillet
        h.reset(test_part(), "Test part");
        h.st.camera.frame(Vec3::new(-60.0, 0.0, 10.0), Vec3::new(20.0, 0.0, 50.0));
        h.steps(2);
        h.key(egui::Key::P);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        h.click(g(&h, -50.0, 20.0));
        h.click(g(&h, -20.0, 20.0));
        // a side drawn a little off the diagonal, Shift held: 45°
        h.hold(Modifiers::SHIFT);
        h.move_to(g(&h, -5.0, 37.0));
        h.click(g(&h, -5.0, 37.0));
        h.hold(Modifiers::NONE);
        h.click(g(&h, 15.0, 37.0));
        // Ctrl + drag from the second point: a 6 mm fillet
        h.hold(Modifiers::CTRL);
        h.drag(g(&h, -20.0, 20.0), g(&h, -20.0, 26.0), 8, false);
        h.steps(2);
        h.shot("zero-pen-1-fillet-drag");
        h.press(g(&h, -20.0, 26.0), false);
        h.hold(Modifiers::NONE);
        h.steps(2);
        if let Some(k) = &h.st.sketch {
            eprintln!("  pen points {:?} corners {:?}", k.pts, k.corner);
        }
        h.key(egui::Key::Enter);
        h.settle();
        h.shot("zero-pen-2-done");
        for f in h.st.doc.features.iter().filter(|f| f.is_path()) {
            eprintln!("  {} corners {:?}", f.name, f.profile.as_ref().map(|p| p.corner.clone()));
        }
    }

    if want("surface") {
        // the Surface tool: an outline filled with no thickness, a corner
        // filleted by Ctrl + drag, Ctrl + Z takes the last point off only
        h.reset(test_part(), "Test part");
        h.st.camera.frame(Vec3::new(-80.0, 0.0, -10.0), Vec3::new(20.0, 0.0, 60.0));
        h.steps(2);
        h.key(egui::Key::U);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        h.click(g(&h, -70.0, 10.0));
        h.click(g(&h, -30.0, 10.0));
        h.click(g(&h, -30.0, 50.0));
        h.click(g(&h, -60.0, 55.0));
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        eprintln!("  after Ctrl+Z: {:?} points", h.st.sketch.as_ref().map(|k| k.pts.len()));
        h.click(g(&h, -70.0, 50.0));
        h.hold(Modifiers::CTRL);
        h.drag(g(&h, -30.0, 10.0), g(&h, -30.0, 18.0), 8, false);
        h.steps(2);
        h.press(g(&h, -30.0, 18.0), false);
        h.hold(Modifiers::NONE);
        h.steps(2);
        if let Some(k) = &h.st.sketch {
            eprintln!("  surface points {:?} corners {:?}", k.pts.len(), k.corner);
        }
        h.shot("zero-surface-1-drawing");
        h.key(egui::Key::Enter);
        h.settle();
        h.shot("zero-surface-2-done");
        for f in h.st.doc.features.iter().filter(|f| f.is_sheet()) {
            eprintln!("  {} sheet points {}", f.name, f.sheet.as_ref().map(|s| s.pts.len()).unwrap_or(0));
        }
        eprintln!("  model errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
    }

    if want("surface-scan") {
        // on the gun's grip, on the scan (Tab switches in the middle of
        // the outline: two points on the plane), one corner filleted
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            h.reset(d, "Gun scan");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            h.st.camera.yaw = 0.35;
            h.st.camera.pitch = 0.25;
            h.st.camera.frame(Vec3::new(-60.0, 5.0, 0.0), Vec3::new(-15.0, 40.0, 20.0));
            h.steps(2);
            h.key(egui::Key::U);
            h.key(egui::Key::Tab);
            eprintln!("  on scan: {}", h.st.surface_on_scan);
            for (x, y) in [(-48.0, 14.0), (-27.0, 14.0), (-27.0, 30.0)] {
                let p = h.screen_of(side(x, y));
                h.move_to(p);
                h.click(p);
            }
            h.key(egui::Key::Tab);
            let p = h.screen_of(side(-48.0, 30.0));
            h.move_to(p);
            h.click(p);
            eprintln!("  points {:?} free {:?}", h.st.sketch.as_ref().map(|k| k.pts.len()), h.st.sketch.as_ref().map(|k| k.free.iter().map(|f| f.is_some()).collect::<Vec<_>>()));
            h.hold(Modifiers::CTRL);
            let a = h.screen_of(side(-27.0, 14.0));
            let b = h.screen_of(side(-27.0, 19.0));
            h.drag(a, b, 8, false);
            h.steps(2);
            h.press(b, false);
            h.hold(Modifiers::NONE);
            h.steps(2);
            h.shot("zero-surface-scan-1-drawing");
            let t = Instant::now();
            h.key(egui::Key::Enter);
            h.settle();
            eprintln!("  built in {:.1} s", t.elapsed().as_secs_f64());
            h.shot("zero-surface-scan-2-done");
            let f = h.st.doc.features.iter().find(|f| f.is_sheet()).cloned();
            eprintln!("  sheet {:?} grid {:?}", f.as_ref().map(|f| f.name.clone()), f.as_ref().and_then(|f| f.sheet.as_ref().map(|s| s.grid)));
            if let Ok(dir) = std::env::var("FORME_SHEET_DUMP") {
                let _ = std::fs::write(format!("{dir}/sheet-doc.json"), serde_json::to_string(&h.st.doc).unwrap_or_default());
            }
            eprintln!("  faces {:?} tris {:?} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.triangles.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
            // selectable in Object mode
            h.key(egui::Key::Q);
            h.st.selection.clear();
            let c = h.screen_of(side(-37.0, 22.0));
            h.click(c);
            h.steps(2);
            eprintln!("  selected {:?}", h.st.selection);
            h.shot("zero-surface-scan-3-selected");
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-surface-scan-4-alone");
            h.st.ref_shown = true;
            // Curve mode (SplitIt's): five points on the scan, one sharp
            h.key(egui::Key::U);
            h.st.surface_curve = true;
            h.st.surface_on_scan = true;
            h.key(egui::Key::Delete);
            for (x, y) in [(-46.0, 16.0), (-37.0, 19.0), (-28.0, 15.0), (-30.0, 28.0), (-45.0, 29.0)] {
                let p = h.screen_of(side(x, y));
                h.move_to(p);
                h.click(p);
            }
            h.hold(Modifiers::SHIFT);
            let p = h.screen_of(side(-28.0, 15.0));
            h.move_to(p);
            h.click(p);
            h.hold(Modifiers::NONE);
            eprintln!("  curve: sharp {:?}", h.st.sketch.as_ref().map(|k| k.sharp.clone()));
            h.shot("zero-surface-scan-5-curve");
            let t = Instant::now();
            h.key(egui::Key::Enter);
            h.settle();
            eprintln!("  curve built in {:.1} s, faces {:?}, errors {:?}", t.elapsed().as_secs_f64(), h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
            h.shot("zero-surface-scan-6-curve-done");
        }
    }

    if want("rdrag") {
        // from Forme Rectify: a drag on an edge makes its fillet, the top
        // bar's option a chamfer, Ctrl + B, a drag on a sketch corner
        h.reset(test_part(), "Test part");
        h.key(egui::Key::Num3);
        let a = h.screen_of(Vec3::new(12.0, 20.0, 15.0));
        h.drag(a, a + egui::vec2(0.0, -40.0), 10, true);
        h.settle();
        h.shot("zero-rdrag-1-edge");
        for f in h.st.doc.features.iter().filter(|f| f.round.is_some()) {
            eprintln!("  {} size {:.3} chamfer {}", f.name, f.round.as_ref().unwrap().size, f.round.as_ref().unwrap().chamfer);
        }
        // a drag on the fillet's face: bigger
        let face = h.screen_of(Vec3::new(14.0, 19.6, 14.6));
        h.drag(face, face + egui::vec2(30.0, 0.0), 10, true);
        h.settle();
        for f in h.st.doc.features.iter().filter(|f| f.round.is_some()) {
            eprintln!("  after face drag: {} size {:.3}", f.name, f.round.as_ref().unwrap().size);
        }
        // the option on Chamfer: another edge
        h.st.round_chamfer = true;
        let b = h.screen_of(Vec3::new(20.0, 8.0, 15.0));
        h.drag(b, b + egui::vec2(30.0, 0.0), 10, true);
        h.settle();
        h.shot("zero-rdrag-2-chamfer");
        // Ctrl + B on a picked edge
        h.st.round_chamfer = false;
        h.key(egui::Key::Escape);
        h.key(egui::Key::Escape);
        let c = h.screen_of(Vec3::new(-20.0, 20.0, 0.0));
        h.click(c);
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::B);
        h.hold(Modifiers::NONE);
        h.settle();
        for f in h.st.doc.features.iter().filter(|f| f.round.is_some()) {
            eprintln!("  {} size {:.3} chamfer {}", f.name, f.round.as_ref().unwrap().size, f.round.as_ref().unwrap().chamfer);
        }
        h.shot("zero-rdrag-3-ctrl-b");
        // a sketch: its corner rounded by a drag in Vertex mode
        h.key(egui::Key::Num1);
        h.st.camera.frame(Vec3::new(-60.0, 0.0, 10.0), Vec3::new(20.0, 0.0, 50.0));
        h.steps(2);
        h.key(egui::Key::L);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        for (x, z) in [(-50.0, 20.0), (-20.0, 20.0), (-20.0, 45.0), (-50.0, 45.0), (-50.0, 20.0)] {
            h.click(g(&h, x, z));
        }
        h.click(g(&h, -30.0, 30.0) + egui::vec2(0.0, -40.0));
        h.settle();
        let sk = h.st.doc.features.iter().find(|f| f.profile.is_some() && !f.is_path()).map(|f| f.id);
        eprintln!("  sketch {:?}", sk);
        h.st.round_chamfer = false;
        h.key(egui::Key::Num2);
        h.steps(2);
        if let Some(id) = sk {
            let top = h.st.doc.feature(id).map(|f| f.prim.height()).unwrap_or(0.0);
            if let Some(v) = h.st.corner_vertex(id, 1, top) {
                let s = h.screen_of(v.as_vec3());
                h.drag(s, s + egui::vec2(-25.0, 25.0), 10, true);
                h.settle();
                eprintln!("  corners {:?} vert_sel {}", h.st.doc.feature(id).and_then(|f| f.profile.as_ref()).map(|p| p.corner.clone()), h.st.vert_sel.len());
                // the same corner dragged again, back towards its point: smaller
                if let Some(v) = h.st.vert_sel.first().copied() {
                    let s = h.screen_of(v.as_vec3());
                    h.drag(s, s + egui::vec2(10.0, -10.0), 10, true);
                    h.settle();
                    eprintln!("  smaller {:?}", h.st.doc.feature(id).and_then(|f| f.profile.as_ref()).map(|p| p.corner.clone()));
                }
            }
        }
        h.shot("zero-rdrag-4-corner");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("marquee") {
        // Maya: a rectangle picks the components the eye sees inside it
        // (F9 vertex, F10 edge, F11 face; Shift adds, Ctrl takes away)
        h.reset(test_part(), "Test part");
        // only what is seen first; BACKFACES (23 nov.) at the end
        h.st.settings.select_through = false;
        let lo = h.screen_of(Vec3::new(-24.0, -2.0, 18.0));
        let hi = h.screen_of(Vec3::new(24.0, 32.0, -18.0));
        let (a, b) = (pos2(lo.x.min(hi.x) - 30.0, lo.y.max(hi.y) + 30.0), pos2(lo.x.max(hi.x) + 30.0, lo.y.min(hi.y) - 30.0));
        h.key(egui::Key::F10);
        let mid = h.screen_of(Vec3::new(4.0, 10.0, 15.0));
        h.drag(a, pos2(mid.x, b.y), 10, false);
        h.steps(2);
        h.shot("zero-marquee-1-edges-drawing");
        h.press(pos2(mid.x, b.y), false);
        h.settle();
        eprintln!("  edges picked {:?}", h.st.edge_sel);
        h.shot("zero-marquee-2-edges");
        h.key(egui::Key::F9);
        h.drag(a, b, 10, true);
        h.settle();
        eprintln!("  vertices picked {} of {} seen", h.st.vert_sel.len(), h.st.visible_vertices().len());
        h.shot("zero-marquee-3-vertices");
        h.key(egui::Key::F11);
        h.drag(a, b, 10, true);
        h.settle();
        eprintln!("  faces picked {}", h.st.face_sel.len());
        // Ctrl: the left half taken away
        h.hold(Modifiers::CTRL);
        h.drag(a, pos2(mid.x, b.y), 10, true);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  faces after Ctrl {}", h.st.face_sel.len());
        h.shot("zero-marquee-4-faces");
        // a thin wall (2 mm): only what the camera sees, its far side never
        // (Romain 21 nov., 0 h 11: "un rectangle de sélection sélectionne
        // les faces arrières"); in X-ray the same. A box seen from a corner
        // shows 3 faces, 9 edges and 7 vertices.
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 60.0, y: 40.0, z: 2.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Thin wall");
        h.st.settings.select_through = false;
        h.settle();
        let (a, b) = (pos2(420.0, 120.0), pos2(1500.0, 800.0));
        for xray in [false, true] {
            if h.st.xray != xray {
                h.hold(Modifiers::ALT);
                h.key(egui::Key::X);
                h.hold(Modifiers::NONE);
                h.settle();
            }
            h.key(egui::Key::F11);
            h.drag(a, b, 10, true);
            h.settle();
            let faces = h.st.face_sel.len();
            if !xray {
                h.shot("zero-marquee-5-thin-faces");
            }
            h.key(egui::Key::F10);
            h.drag(a, b, 10, true);
            h.settle();
            let edges = h.st.edge_sel.len();
            if xray {
                h.shot("zero-marquee-6-thin-xray-edges");
            }
            h.key(egui::Key::F9);
            h.drag(a, b, 10, true);
            h.settle();
            eprintln!("  thin wall, x-ray {}: {faces} faces, {edges} edges, {} vertices picked (seen: 3, 9, 7)", h.st.xray, h.st.vert_sel.len());
        }
        if h.st.xray {
            h.hold(Modifiers::ALT);
            h.key(egui::Key::X);
            h.hold(Modifiers::NONE);
        }
        // BACKFACES on (Romain 23 nov., 14 h 51: "il doit prendre toutes
        // les faces y compris celle derrière", backface culling off): the
        // far side too, 6 faces, 12 edges, 8 vertices
        h.st.settings.select_through = true;
        h.key(egui::Key::F11);
        h.drag(a, b, 10, true);
        h.settle();
        let faces = h.st.face_sel.len();
        h.shot("zero-marquee-7-thin-backfaces");
        h.key(egui::Key::F10);
        h.drag(a, b, 10, true);
        h.settle();
        let edges = h.st.edge_sel.len();
        h.key(egui::Key::F9);
        h.drag(a, b, 10, true);
        h.settle();
        eprintln!("  thin wall, backfaces: {faces} faces, {edges} edges, {} vertices picked (all: 6, 12, 8)", h.st.vert_sel.len());
    }

    if want("fill-hole") {
        // Fill Hole (Romain 23 nov., 14 h 52: "Il faut un tool fillHole"):
        // two faces of a block deleted (one hole round both), the toast's
        // Fill hole; then a face deleted again, its border picked in Edge
        // mode, its window's Fill hole
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.st.settings.select_through = false;
        h.settle();
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::NONE);
        h.settle();
        h.key(egui::Key::Delete);
        h.settle();
        eprintln!("  deleted: toast {:?}", h.st.toast.as_ref().map(|t| (t.text.clone(), t.acts.iter().map(|a| a.0.clone()).collect::<Vec<_>>())));
        h.steps(3);
        h.shot("zero-fill-1-deleted");
        let act = h.st.toast.as_ref().and_then(|t| t.acts.first().map(|a| a.1));
        if let Some(a) = act {
            h.st.toast_act(a);
        }
        h.settle();
        let open = |h: &Harness| h.st.model.as_ref().map(|m| m.edges.iter().filter(|e| !e.seam && (e.faces[0] < 0 || e.faces[1] < 0)).count());
        eprintln!("  filled from the toast: faces {:?}, open edges {:?}, errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), open(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-fill-2-filled");
        // the front deleted, its border picked, the window's button
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(-5.0, 8.0, 15.0)));
        h.key(egui::Key::Delete);
        h.settle();
        h.st.toast = None;
        h.key(egui::Key::F10);
        h.click(h.screen_of(Vec3::new(-10.0, 0.0, 15.0)));
        h.settle();
        h.steps(3);
        eprintln!("  border picked: {:?}, open edges {:?}", h.st.border_edges_picked(), open(&h));
        h.shot("zero-fill-3-border-picked");
        let at = h.st.border_edges_picked();
        h.st.fill_holes(at);
        h.settle();
        eprintln!("  filled: faces {:?}, open edges {:?}, errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), open(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-fill-4-closed");
    }

    if want("convert") {
        // Ctrl + a mode (Maya's Convert Selection; Romain 23 nov., 16 h 11)
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.settle();
        let count = |h: &Harness| format!("{:?}: faces {}, edges {}, vertices {}, shapes {}", h.st.sel_mode, h.st.face_sel.len(), h.st.edge_sel.len(), h.st.vert_sel.len(), h.st.selection.len());
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.settle();
        eprintln!("  picked: {}", count(&h));
        h.shot("zero-convert-1-face");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::F10);
        h.hold(Modifiers::NONE);
        h.steps(3);
        eprintln!("  Ctrl + F10: {}", count(&h));
        h.shot("zero-convert-2-edges");
        h.st.convert_selection(SelMode::Vertex);
        h.steps(3);
        eprintln!("  to vertices: {}", count(&h));
        h.shot("zero-convert-3-vertices");
        h.st.convert_selection(SelMode::Face);
        h.steps(3);
        eprintln!("  to faces: {}", count(&h));
        h.shot("zero-convert-4-faces");
        h.st.convert_selection(SelMode::Object);
        h.steps(3);
        eprintln!("  to object: {}", count(&h));
        h.st.convert_selection(SelMode::Edge);
        h.steps(3);
        eprintln!("  object to edges: {}", count(&h));
        // one edge to its two faces
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        h.click(h.screen_of(Vec3::new(8.0, 20.0, 15.0)));
        h.st.convert_selection(SelMode::Face);
        h.steps(3);
        eprintln!("  one edge to faces: {}", count(&h));
        h.shot("zero-convert-5-edge-to-faces");
        h.st.undo();
        h.steps(2);
        eprintln!("  undo: {}", count(&h));
    }

    if want("settings") {
        // Romain 23 nov., 17 h 59: the Settings window (light theme, the
        // interface's size), the Documents window clickable after its dim
        // closed it once, Q after an Inset (its faces picked again), a
        // material with no face picked (the whole element)
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.settle();
        let gear = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new("settings-btn"))).map(|r| r.center());
        eprintln!("  gear at {gear:?}");
        if let Some(g) = gear {
            h.click(g);
        }
        h.steps(3);
        eprintln!("  settings open: {}", h.st.settings_open);
        h.shot("zero-settings-1-window");
        // the Interface size: its buttons clicked (Romain 24 nov., 8 h 37)
        for pct in [75u32, 125, 100] {
            if let Some(r) = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new(("ui-scale-btn", pct)))) {
                h.click(r.center());
                h.steps(4);
                eprintln!("  clicked {pct} %: {:.0} %", h.st.settings.ui_scale * 100.0);
                h.shot(&format!("zero-settings-2-size-{pct}"));
            } else {
                eprintln!("  no {pct} % button");
            }
        }
        h.st.settings.light = true;
        h.st.settings.ui_scale = 1.25;
        h.steps(4);
        h.shot("zero-settings-2-light-125");
        h.st.settings.light = false;
        h.st.settings.ui_scale = 1.0;
        h.st.settings_open = false;
        h.steps(4);
        // the Documents window: closed by a click on its dim, opened again,
        // its name field clicked
        h.st.files_open = true;
        h.steps(3);
        h.click(Pos2::new(60.0, 860.0));
        h.steps(3);
        eprintln!("  closed by the dim: {}", !h.st.files_open);
        h.st.files_open = true;
        h.steps(3);
        h.click(Pos2::new(700.0, 385.0));
        h.steps(3);
        let focus = h.ctx.memory(|m| m.focused());
        eprintln!("  reopened: open {}, a field focused {:?}", h.st.files_open, focus.is_some());
        h.shot("zero-settings-3-documents");
        h.st.files_open = false;
        h.steps(3);
        // Inset on two faces, then Q: the two inset faces picked, the Face
        // window again
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.hold(Modifiers::NONE);
        h.key(egui::Key::I);
        h.settle();
        eprintln!("  inset: selected {:?}, faces {}", h.st.selection, h.st.face_sel.len());
        h.key(egui::Key::Q);
        h.settle();
        h.steps(3);
        eprintln!("  Q: {:?}, selected {:?}, faces {:?}", h.st.sel_mode, h.st.selection, h.st.face_sel.iter().map(|r| r.tag).collect::<Vec<_>>());
        h.shot("zero-settings-4-q-after-inset");
        // a material with no face picked: the whole element
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.steps(2);
        eprintln!("  clicked: faces {:?}, last element {:?}", h.st.face_sel.iter().map(|r| r.tag).collect::<Vec<_>>(), h.st.last_element);
        h.st.face_sel.clear();
        h.steps(2);
        h.st.apply_material(3);
        eprintln!("  toast {:?}", h.st.toast.as_ref().map(|t| t.text.clone()));
        h.steps(2);
        eprintln!("  material with no face picked: block material {:?}, painted faces {}", h.st.doc.features.first().map(|f| f.material), h.st.doc.paint.len());
    }

    if want("multi") {
        // The tools on several picked components (Romain 23 nov., 15 h 19:
        // "Les tools doivent fonctionner sur multi selection… 2 faces, fait
        // Inset, ça perform que sur 1 face"): three faces inset with I, the
        // window's sizes given to all, undone in one step; Ctrl + drag on
        // two faces; two edges pulled out by Shift + drag
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.settle();
        let pushes = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.push.as_ref().map(|p| (f.name.clone(), p.inset, p.depth))).collect::<Vec<_>>();
        let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  picked {} faces", h.st.face_sel.len());
        h.shot("zero-multi-1-picked");
        h.key(egui::Key::I);
        h.settle();
        h.steps(3);
        eprintln!("  I: {:?}, selected {:?}, errors {:?}", pushes(&h), h.st.selection, errs(&h));
        h.shot("zero-multi-2-inset");
        h.st.set_push(4.0, 0.0, true);
        h.st.set_push(4.0, -3.0, true);
        h.st.end_live();
        h.settle();
        h.steps(3);
        eprintln!("  window 4 mm then depth -3: {:?}, errors {:?}", pushes(&h), errs(&h));
        h.shot("zero-multi-3-sized");
        // one undo takes the depth, one the inset size, one all three insets
        h.st.undo();
        h.st.undo();
        h.st.undo();
        h.settle();
        eprintln!("  three undos: {:?}", pushes(&h));
        // Ctrl + drag on two picked faces
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let top = h.screen_of(Vec3::new(0.0, 20.0, 0.0));
        h.click(top);
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.hold(Modifiers::CTRL);
        h.press(top, true);
        for i in 1..=10 {
            h.move_to(top + egui::vec2(4.0 * i as f32, 0.0));
        }
        h.press(top + egui::vec2(40.0, 0.0), false);
        h.hold(Modifiers::NONE);
        h.settle();
        h.steps(3);
        eprintln!("  Ctrl + drag: {:?}, errors {:?}", pushes(&h), errs(&h));
        h.shot("zero-multi-4-ctrl-drag");
        h.st.undo();
        h.settle();
        // two top edges pulled out together
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        let e1 = h.screen_of(Vec3::new(20.0, 20.0, 0.0));
        h.click(e1);
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(-20.0, 20.0, 0.0)));
        h.hold(Modifiers::NONE);
        eprintln!("  edges picked {}", h.st.edge_sel.len());
        let up = h.screen_of(Vec3::new(20.0, 26.0, 0.0));
        h.hold(Modifiers::SHIFT);
        h.press(e1, true);
        for i in 1..=10 {
            h.move_to(e1 + (up - e1) * (i as f32 / 10.0));
        }
        h.press(up, false);
        h.hold(Modifiers::NONE);
        h.settle();
        h.steps(3);
        let tw = h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.comps().count(), (t.delta * 100.0).round() / 100.0))).collect::<Vec<_>>();
        eprintln!("  Shift + drag on 2 edges: {:?}, errors {:?}", tw, errs(&h));
        h.shot("zero-multi-5-edges-pulled");
    }

    if want("panels") {
        // Romain 24 nov., 6 h 18: the shape list alone, Q W E R in the top
        // bar, the Transform Values under W / E / R (right click or held),
        // the view ball a sphere, Import scan in the scene list
        let mut d = Doc::default();
        let a = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let b = d.add(Op::Add, Prim::Cylinder { radius: 8.0, height: 30.0 }, DVec3::new(40.0, 0.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Block");
        h.st.settings.nav = true;
        h.settle();
        h.key(egui::Key::Escape);
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.steps(3);
        h.shot("zero-panels-1-selected");
        let btn = |h: &Harness, i: usize| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new(("gizmo-btn", i)))).map(|r| r.center());
        if let Some(w) = btn(&h, 1) {
            h.rpress(w, true);
            h.rpress(w, false);
            h.steps(3);
        }
        eprintln!("  right click on W: values open {}", h.ctx.data(|d| d.get_temp::<(u8, egui::Rect)>(egui::Id::new("xform-pop"))).is_some());
        h.shot("zero-panels-2-move-values");
        h.key(egui::Key::Escape);
        h.steps(2);
        // held on E
        if let Some(e) = btn(&h, 2) {
            h.press(e, true);
            for _ in 0..35 {
                h.step();
            }
            h.press(e, false);
            h.steps(3);
        }
        eprintln!("  held on E: gizmo {:?}, values open {}", h.st.gizmo, h.ctx.data(|d| d.get_temp::<(u8, egui::Rect)>(egui::Id::new("xform-pop"))).is_some());
        h.shot("zero-panels-3-rotate-held");
        h.key(egui::Key::Escape);
        // a group: its own transform
        h.st.selection = vec![a, b];
        h.st.group_selection();
        h.steps(3);
        if let Some(r) = btn(&h, 3) {
            h.rpress(r, true);
            h.rpress(r, false);
            h.steps(3);
        }
        h.shot("zero-panels-4-group-scale-values");
        h.key(egui::Key::Escape);
        h.st.ungroup(h.st.doc.groups[0].id);
        h.steps(2);
        // renamed in the list by a double-click
        // past the double-click time of the clicks before
        h.steps(30);
        if let Some(p) = h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("row", a)))) {
            h.click(p);
            h.click(p);
            h.steps(2);
            eprintln!("  renaming: {:?}", h.ctx.data(|d| d.get_temp::<(u8, u32)>(egui::Id::new("tree-rename"))));
            h.type_text("Base");
            eprintln!("  typed: {:?}", h.ctx.data(|d| d.get_temp::<String>(egui::Id::new("tree-rename-buf"))));
            h.key(egui::Key::Enter);
            h.steps(3);
        }
        eprintln!("  renamed: {:?}", h.st.doc.feature(a).map(|f| f.name.clone()));
        h.shot("zero-panels-5-renamed");
    }

    if want("history-off") {
        // History off (Romain 23 nov., 22 h 05: "mettre une option de
        // history en OFF"): an inset then an extrusion on a block, each
        // folded into the block once made; Ctrl + Z brings the history back
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.st.settings.history_off = true;
        let list = |h: &Harness| h.st.doc.features.iter().map(|f| format!("{}{}", f.name, if f.frozen.is_some() { " (one solid)" } else { "" })).collect::<Vec<_>>();
        let wait = |h: &mut Harness| {
            for _ in 0..4 {
                h.settle();
                h.steps(3);
            }
        };
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.key(egui::Key::I);
        wait(&mut h);
        eprintln!("  after I: {:?}, toast {:?}", list(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-history-off-1-inset");
        h.key(egui::Key::F11);
        let top = h.screen_of(Vec3::new(0.0, 20.0, 0.0));
        h.click(top);
        let up = h.screen_of(Vec3::new(0.0, 28.0, 0.0));
        h.hold(Modifiers::SHIFT);
        h.press(top, true);
        for i in 1..=10 {
            h.move_to(top + (up - top) * (i as f32 / 10.0));
        }
        h.press(up, false);
        h.hold(Modifiers::NONE);
        wait(&mut h);
        eprintln!("  after Shift + drag: {:?}, errors {:?}", list(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-history-off-2-extruded");
        h.st.undo();
        wait(&mut h);
        eprintln!("  undo: {:?}", list(&h));
        h.shot("zero-history-off-3-undo");
        // a plain cube scaled then turned with History off (Romain's journal,
        // 24 nov., 5 h 17: each Rotate and Scale followed by "Undo")
        let mut d = Doc::default();
        let c = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.settings.history_off = true;
        h.key(egui::Key::Escape);
        h.key(egui::Key::Num1);
        h.st.selection = vec![c];
        for (key, name) in [(egui::Key::R, "scale"), (egui::Key::E, "rotate")] {
            h.key(key);
            h.steps(2);
            h.settle();
            let Some(pivot) = h.st.pivot() else { continue };
            let pivot = pivot.as_vec3();
            let v = h.st.view();
            let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
            let (a, b) = if name == "scale" {
                (h.screen_of(pivot + Vec3::X * k * 0.6), h.screen_of(pivot + Vec3::X * k * 1.3))
            } else {
                (h.screen_of(pivot + Vec3::new(0.0, 0.0, 1.0) * k), h.screen_of(pivot + Vec3::new(0.7, 0.0, 0.7) * k))
            };
            h.move_to(a);
            h.steps(2);
            eprintln!("  {name}: handle {:?}", h.st.hot_handle);
            h.drag(a, b, 10, true);
            wait(&mut h);
            let undo: Vec<String> = h.st.undo_labels();
            eprintln!("  {name}: {:?}, undo {:?}, toast {:?}, prim {:?} rot {:?}", list(&h), undo, h.st.toast.as_ref().map(|t| t.text.clone()), h.st.doc.feature(c).map(|f| f.prim), h.st.doc.feature(c).map(|f| f.rot));
        }
        h.shot("zero-history-off-4-scaled-turned");
    }

    if want("objects") {
        // Objects (Romain 24 nov., 6 h 01: "nommer un UBER Object afin de
        // hiérarchiser… je voudrais que le Cube soustraie le gros pavé vert
        // mais pas le cylindre"): his scene's three shapes (a green block, a
        // cylinder lying on it, a cube cutting both) opened: one Object;
        // the cylinder made an Object of its own: not cut any more; a
        // click takes an Object, a double-click enters it
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 60.0, y: 30.0, z: 40.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(b).unwrap().material = 1;
        let c = d.add(Op::Add, Prim::Cylinder { radius: 9.0, height: 60.0 }, DVec3::new(-30.0, 30.0, 0.0), DQuat::from_rotation_z(-std::f64::consts::FRAC_PI_2));
        d.feature_mut(c).unwrap().material = 4;
        let k = d.add(Op::Carve, Prim::Box { x: 14.0, y: 30.0, z: 14.0 }, DVec3::new(18.0, 22.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Block");
        let wait = |h: &mut Harness| {
            for _ in 0..4 {
                h.settle();
                h.steps(3);
            }
        };
        wait(&mut h);
        let objs = |h: &Harness| h.st.doc.objects.iter().map(|o| format!("{} {:?}", o.name, o.members)).collect::<Vec<_>>();
        eprintln!("  opened: {:?}", objs(&h));
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(-20.0, 30.0, 15.0)));
        h.steps(3);
        eprintln!("  click on the block: selection {:?}, object {:?}", h.st.selection, h.st.selected_object().map(|o| o.name.clone()));
        h.shot("zero-objects-1-one-object");
        // the cylinder out, as its row's "New Object from it"
        h.st.shapes_to_object(&[c], None);
        wait(&mut h);
        eprintln!("  cylinder alone: {:?}, faces of the cylinder {}", objs(&h), h.st.model.as_ref().map(|m| m.faces.iter().filter(|f| f.tag.is_some_and(|t| t.feature == c)).count()).unwrap_or(0));
        h.click(h.screen_of(Vec3::new(-20.0, 30.0, 15.0)));
        h.steps(3);
        h.shot("zero-objects-2-cylinder-alone");
        // a double-click on the block: into its Object, the block alone
        let at = h.screen_of(Vec3::new(-20.0, 30.0, 15.0));
        h.click(at);
        h.click(at);
        h.steps(3);
        eprintln!("  double-click: open {:?}, selection {:?}", h.st.open_object, h.st.selection);
        h.shot("zero-objects-3-entered");
        h.key(egui::Key::Escape);
        h.steps(3);
        eprintln!("  Esc: open {:?}, selection {:?}", h.st.open_object, h.st.selection);
        // the cube made Intersect from its glyph, then Sub again
        h.st.cycle_op(k);
        h.st.cycle_op(k);
        wait(&mut h);
        h.shot("zero-objects-4-intersect");
        h.st.cycle_op(k);
        // a new cube on the cylinder: in the cylinder's Object
        let mut n = 0;
        h.st.edit("Cube", |d| n = d.add(Op::Add, Prim::Box { x: 8.0, y: 8.0, z: 8.0 }, DVec3::new(-34.0, 39.0, 0.0), DQuat::IDENTITY));
        wait(&mut h);
        eprintln!("  new cube: in {:?} (cylinder's {:?})", h.st.doc.object_of(n), h.st.doc.object_of(c));
        h.st.select_object(h.st.doc.object_of(c).unwrap(), false);
        h.steps(3);
        h.shot("zero-objects-5-new-cube");
        // the new cube's row dragged onto the block's Object row (Romain
        // 7 h 32: "déplacer des sous-éléments d'un objet à un autre")
        let pos = |h: &Harness, id: egui::Id| h.ctx.data(|d| d.get_temp::<Pos2>(id));
        let ob = h.st.doc.object_of(b).unwrap();
        h.st.select(None, false);
        h.steps(3);
        if let (Some(from), Some(to)) = (pos(&h, egui::Id::new(("row", n))), pos(&h, egui::Id::new(("object-row", ob)))) {
            h.move_to(from);
            h.steps(1);
            h.press(from, true);
            for k in 1..=12 {
                h.move_to(from + (to - from) * (k as f32 / 12.0));
                h.steps(1);
            }
            h.shot("zero-objects-6-dragging");
            h.press(to, false);
            wait(&mut h);
            eprintln!("  row dropped: cube in {:?} (block's {:?}): {:?}", h.st.doc.object_of(n), ob, objs(&h));
        } else {
            eprintln!("  rows not drawn");
        }
        h.shot("zero-objects-7-dropped");
        // F2 renames the Object selected
        h.st.select_object(ob, false);
        h.steps(2);
        h.key(egui::Key::F2);
        h.steps(2);
        h.type_text("Body");
        h.steps(1);
        h.key(egui::Key::Enter);
        h.move_to(Pos2::new(900.0, 600.0));
        h.steps(3);
        eprintln!("  F2: {:?}", objs(&h));
        h.shot("zero-objects-8-renamed");
    }

    if want("object-xf") {
        // Romain 24 nov., 10 h 03: "une seule entité comme si je scale un
        // mesh". A block with a hole, a fillet and an inset (one Object), a
        // post beside it (another): the Object moved, turned, scaled, then
        // stretched by a side square; an inset made on it stretched; each
        // step's kernel time. Then 10 h 21's list: T on three faces twice,
        // the Knife's notches, an extrusion keeping its base line
        let tg = |f: u32, s: u16| FaceTag { feature: f, sub: s }.pack();
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, DVec3::new(-8.0, -5.0, 0.0), DQuat::IDENTITY);
        d.add_round(3.0, false, vec![EdgeRef { faces: [tg(b, 2), tg(b, 4)], at: DVec3::new(0.0, 20.0, 15.0) }]);
        d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: tg(b, 2), at: DVec3::new(10.0, 20.0, -5.0) }, inset: 2.0, depth: -1.0, keep: false, draft: 0.0 });
        d.add(Op::Add, Prim::Cylinder { radius: 6.0, height: 15.0 }, DVec3::new(60.0, 0.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Block");
        let mut log: Vec<String> = vec![];
        let state = |h: &Harness, what: &str| {
            let m = h.st.model.as_ref();
            let o = h.st.doc.objects.iter().find(|o| o.members.contains(&b));
            eprintln!(
                "  {what}: kernel {:.0} ms, {} faces, errors {:?}, frame {:?}, stretched {}",
                m.map_or(0.0, |m| m.ms),
                m.map_or(0, |m| m.faces.len()),
                m.map(|m| m.errors.clone()).unwrap_or_default(),
                o.map(|o| (o.frame.t.to_array().map(|v| (v * 100.0).round() / 100.0), (o.frame.s * 1000.0).round() / 1000.0)),
                o.is_some_and(|o| h.st.doc.is_stretched(o.id))
            );
        };
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(5.0, 20.0, -8.0)));
        eprintln!("  picked: {:?} (Object {:?})", h.st.selection, h.st.selected_object().map(|o| o.name.clone()));
        h.shot("zero-object-xf-1-picked");
        let ids = h.st.selection.clone();
        gizmo_drag(&mut h, &mut log, "Object moved (and undone)", &ids, Vec3::X, "");
        h.st.selection = ids.clone();
        // moved along X by the arrow
        h.key(egui::Key::W);
        h.steps(2);
        let gz = |h: &Harness| {
            let pivot = h.st.pivot().unwrap().as_vec3();
            let v = h.st.view();
            (pivot, v.pixel_size_at((pivot - v.eye).length()) * 78.0)
        };
        let (pv, k) = gz(&h);
        h.drag(h.screen_of(pv + Vec3::X * k * 0.8), h.screen_of(pv + Vec3::X * (k * 0.8 + 25.0)), 12, true);
        h.settle();
        state(&h, "moved");
        h.shot("zero-object-xf-2-moved");
        // turned 30° round Y
        h.key(egui::Key::E);
        h.steps(2);
        let (pv, k) = gz(&h);
        let a = h.screen_of(pv + Vec3::X * k);
        let c = h.screen_of(pv + Vec3::new(0.866, 0.0, -0.5) * k);
        h.move_to(a);
        h.steps(2);
        h.hold(Modifiers::SHIFT);
        h.drag(a, c, 10, true);
        h.hold(Modifiers::NONE);
        h.settle();
        state(&h, "turned");
        h.shot("zero-object-xf-3-turned");
        // scaled ×1.5 by the white cube (to the right)
        h.key(egui::Key::R);
        h.steps(2);
        let (pv, _) = gz(&h);
        let s0 = h.screen_of(pv);
        h.drag(s0, s0 + vec2(70.2, 0.0), 12, true);
        h.settle();
        state(&h, "scaled");
        h.shot("zero-object-xf-4-scaled");
        // stretched by its +X side's square
        if let Some(cg) = h.st.cage() {
            let g = cg.point([1, 0, 0]);
            let to = g + cg.axis(0) * 15.0;
            h.move_to(h.screen_of(g.as_vec3()));
            h.steps(2);
            eprintln!("  side grip hovered: {:?}", h.st.hot_handle);
            h.drag(h.screen_of(g.as_vec3()), h.screen_of(to.as_vec3()), 12, true);
            h.settle();
            h.settle();
        }
        state(&h, "stretched");
        h.shot("zero-object-xf-5-stretched");
        // an inset on its top as it is seen, stretched
        let top = {
            let m = h.st.model.as_ref().unwrap();
            let i = m.faces.iter().position(|f| f.tag.is_some_and(|t| t.feature == b && t.sub == 2)).unwrap_or(0);
            let tri = m.tri_face.iter().position(|&f| f as usize == i).unwrap_or(0);
            let t = m.triangles[tri];
            (0..3).map(|j| Vec3::from(m.positions[t[j] as usize])).sum::<Vec3>() / 3.0
        };
        h.key(egui::Key::F11);
        h.click(h.screen_of(top));
        h.key(egui::Key::I);
        h.settle();
        state(&h, "inset on the stretched top");
        h.shot("zero-object-xf-6-inset");
        let n = h.st.doc.features.len();
        eprintln!("  features: {n}, undo steps: {}", h.st.undo.len());
        for l in &log {
            eprintln!("  {l}");
        }
        // T on three faces of a block, twice: each along its own normal
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::NONE);
        h.key(egui::Key::T);
        h.steps(2);
        for round in 0..2 {
            let (pv, k) = gz(&h);
            let n = h.st.gizmo_rot() * DVec3::Y;
            let a = h.screen_of(pv + n.as_vec3() * k * 0.8);
            h.drag(a, h.screen_of(pv + n.as_vec3() * (k * 0.8 + 4.0)), 10, true);
            h.settle();
            let tw: Vec<String> = h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| format!("{} {:?}", f.name, t.delta.to_array().map(|v| (v * 100.0).round() / 100.0)))).collect();
            eprintln!("  T drag {}: faces still picked {}, steps {tw:?}, bounds {:?}", round + 1, h.st.face_sel.len(), h.st.model.as_ref().and_then(|m| m.bounds()));
        }
        h.shot("zero-object-xf-7-normals");
        // an extrusion keeping its base line
        let mut d = Doc::default();
        let bb = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let ins = d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: tg(bb, 4), at: DVec3::new(0.0, 10.0, 15.0) }, inset: 5.0, depth: 0.0, keep: false, draft: 0.0 });
        d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: ins, sub: 1 }.pack(), at: DVec3::new(0.0, 10.0, 15.0) }, inset: 0.0, depth: 8.0, keep: true, draft: 0.0 });
        d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: tg(bb, 2), at: DVec3::new(0.0, 20.0, 0.0) }, inset: 0.0, depth: 6.0, keep: true, draft: 0.0 });
        h.reset(d, "Block");
        eprintln!("  extrusions kept: {} faces, errors {:?}", h.st.model.as_ref().map_or(0, |m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-object-xf-8-keep-line");
        // the Knife's notches: Ctrl over an edge of a box
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.key(egui::Key::K);
        h.hold(Modifiers::CTRL);
        h.move_to(h.screen_of(Vec3::new(7.3, 20.0, 15.0)));
        h.steps(3);
        eprintln!("  knife notch: {:?}", h.st.gizmo_readout);
        h.shot("zero-object-xf-9-knife-notch");
        h.hold(Modifiers::NONE);
    }

    if want("universal") {
        // Y, the universal box (Romain 24 nov., 10 h 21: "un qui regroupe en
        // même temps le Translate, rotate et scale"): a block turned 30° with
        // a hole; its box's arrow, an arc, a side square, the ring
        let mut d = Doc::default();
        let q = DQuat::from_rotation_y(0.5236);
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, q);
        d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, q * DVec3::new(-8.0, -5.0, 0.0), q);
        h.reset(d, "Block");
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(8.0, 20.0, 4.0)));
        h.key(egui::Key::Y);
        h.steps(3);
        let say = |h: &Harness, what: &str| {
            let o = h.st.doc.objects.first();
            eprintln!("  {what}: frame {:?}, hot {:?}, errors {:?}", o.map(|o| (o.frame.t.to_array().map(|v| (v * 10.0).round() / 10.0), o.frame.q.to_axis_angle().1.to_degrees().round(), (o.frame.s * 100.0).round() / 100.0)), h.st.hot_handle, h.st.model.as_ref().map(|m| m.errors.clone()));
        };
        h.shot("zero-universal-1-box");
        let cb = h.st.cage().unwrap();
        let v = h.st.view();
        let px = |w: DVec3| v.pixel_size_at((w.as_vec3() - v.eye).length()) as f64;
        // the +X side's arrow, along the box's own X
        let g = cb.point([1, 0, 0]);
        let a0 = g + cb.axis(0) * px(g) * 30.0;
        h.move_to(h.screen_of(a0.as_vec3()));
        h.steps(2);
        say(&h, "arrow hovered");
        h.shot("zero-universal-2-arrow-hover");
        h.drag(h.screen_of(a0.as_vec3()), h.screen_of((a0 + cb.axis(0) * 15.0).as_vec3()), 12, true);
        h.settle();
        say(&h, "moved 15 along its X");
        // an arc round the vertical (an edge along Y)
        let cb = h.st.cage().unwrap();
        let m = cb.point([1, 0, 1]);
        let r = px(m) * 18.0;
        let a1 = m + (cb.axis(0) + cb.axis(2)).normalize() * r;
        h.move_to(h.screen_of(a1.as_vec3()));
        h.steps(2);
        say(&h, "arc hovered");
        let piv = h.st.pivot().unwrap();
        let to = piv + DQuat::from_rotation_y(-0.6) * (a1 - piv);
        h.hold(Modifiers::SHIFT);
        h.drag(h.screen_of(a1.as_vec3()), h.screen_of(to.as_vec3()), 12, true);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "turned by its arc");
        h.shot("zero-universal-3-turned");
        // its +Z side's square: stretched
        let cb = h.st.cage().unwrap();
        let g = cb.point([0, 0, 1]);
        h.move_to(h.screen_of(g.as_vec3()));
        h.steps(2);
        say(&h, "side square hovered");
        h.drag(h.screen_of(g.as_vec3()), h.screen_of((g + cb.axis(2) * 10.0).as_vec3()), 12, true);
        h.settle();
        h.settle();
        say(&h, "stretched along its Z");
        h.shot("zero-universal-4-stretched");

        // components (Romain 24 nov., 11 h 04): a face along its normal, an
        // edge's arrows and centre, a vertex alone sliding on its edges
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        let tweaks = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.delta.to_array().map(|v| (v * 100.0).round() / 100.0)))).collect::<Vec<_>>();
        let arrow_of = |h: &Harness, dir: DVec3| {
            let v = h.st.view();
            let q = h.st.pivot().unwrap();
            let px = v.pixel_size_at((q.as_vec3() - v.eye).length()) as f64;
            q + dir * px * 44.0
        };
        // a face: its arrow along its normal
        h.key(egui::Key::Num4);
        h.click(h.screen_of(Vec3::new(6.0, 20.0, 4.0)));
        h.key(egui::Key::Y);
        h.steps(3);
        h.shot("zero-universal-5-face");
        let a = arrow_of(&h, DVec3::Y);
        h.move_to(h.screen_of(a.as_vec3()));
        h.steps(2);
        say(&h, "face's normal arrow hovered");
        h.drag(h.screen_of(a.as_vec3()), h.screen_of((a + DVec3::Y * 6.0).as_vec3()), 12, true);
        h.settle();
        eprintln!("  face moved along its normal: {:?}", tweaks(&h));
        h.shot("zero-universal-6-face-moved");
        // an edge: along it (its ends' squares and arrows), across (arrows
        // from the centre), the ring and the cube
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(0.0, 20.0 + 6.0, 15.0)));
        h.steps(3);
        h.shot("zero-universal-7-edge");
        let n = h.st.cage().map(|c| c.frame * DVec3::Z).unwrap_or(DVec3::Z);
        let a = arrow_of(&h, n);
        h.move_to(h.screen_of(a.as_vec3()));
        h.steps(2);
        say(&h, "edge's cross arrow hovered");
        h.drag(h.screen_of(a.as_vec3()), h.screen_of((a + n * 4.0).as_vec3()), 12, true);
        h.settle();
        eprintln!("  edge moved across: {:?}", tweaks(&h));
        // a vertex alone: an arrow along each of its edges
        h.key(egui::Key::Num2);
        h.click(h.screen_of(Vec3::new(20.0, 26.0, -15.0)));
        h.steps(3);
        eprintln!("  picked vertices {:?}", h.st.vert_sel);
        let dirs = h.st.slide_dirs();
        eprintln!("  vertex alone: {} edges to slide on {:?}", dirs.len(), dirs.iter().map(|d| d.to_array().map(|v| (v * 100.0).round() / 100.0)).collect::<Vec<_>>());
        h.shot("zero-universal-8-vertex");
        if let Some(dir) = dirs.iter().copied().max_by(|a, b| (-a.x).partial_cmp(&-b.x).unwrap()) {
            let a = arrow_of(&h, dir);
            h.move_to(h.screen_of(a.as_vec3()));
            h.steps(2);
            say(&h, "slide arrow hovered");
            h.drag(h.screen_of(a.as_vec3()), h.screen_of((a + dir * 8.0).as_vec3()), 12, true);
            h.settle();
            eprintln!("  vertex slid along its edge: {:?}", tweaks(&h));
            h.shot("zero-universal-9-vertex-slid");
        }
    }

    if want("side-scale") {
        // Romain 24 nov., 7 h 16: the scale gizmo's side squares (one
        // direction only, the side across staying), Shift's 15° steps on
        // the rotate rings, Import scan in the Documents window
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.key(egui::Key::R);
        h.steps(3);
        let grip = h.screen_of(Vec3::new(20.0, 10.0, 0.0));
        h.move_to(grip);
        h.steps(2);
        eprintln!("  hover +X side: {:?}", h.st.hot_handle);
        h.shot("zero-side-scale-1-grips");
        let to = h.screen_of(Vec3::new(32.0, 10.0, 0.0));
        h.drag(grip, to, 12, true);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        let f = h.st.doc.feature(b).unwrap();
        let (lo, hi) = f.bounds();
        eprintln!("  after +X side drag: prim {:?}, x {:.2}..{:.2}", f.prim, lo.x, hi.x);
        h.shot("zero-side-scale-2-dragged");
        // rotate with Shift: 15° steps
        h.key(egui::Key::E);
        h.steps(3);
        let pivot = h.st.pivot().unwrap().as_vec3();
        let v = h.st.view();
        let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
        let a = h.screen_of(pivot + Vec3::new(1.0, 0.0, 0.0) * k);
        let bq = h.screen_of(pivot + Vec3::new(0.8, 0.0, -0.6) * k);
        h.move_to(a);
        h.steps(2);
        eprintln!("  ring: {:?}", h.st.hot_handle);
        h.hold(Modifiers::SHIFT);
        h.drag(a, bq, 10, true);
        h.hold(Modifiers::NONE);
        h.settle();
        let r = h.st.doc.feature(b).unwrap().rot;
        let (ax, ang) = r.to_axis_angle();
        eprintln!("  rotated with Shift: {:.3}° about {:?}", ang.to_degrees(), ax);
        h.shot("zero-side-scale-3-rotated");
        h.st.files_open = true;
        h.steps(3);
        h.shot("zero-side-scale-4-documents");
    }

    if want("xfreeze") {
        // Romain 24 nov., 12 h 24: "ça ne fonctionne plus sur un simple Cube
        // qui a été scale. On dirait il manque un FreezeTransform". A cube
        // alone stretched by its +X side square: its sizes change, no
        // stretch kept; then a fillet and a 2 mm shell on it, each timed.
        // Then a block with a fillet stretched (kept as a stretch), Freeze
        // Transform. Then Align onto the world and the grid; the Sub
        // Outliner newest first; a cube drawn in the Front view.
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::new(13.0, 0.0, 7.0), DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(13.0, 20.0, 7.0)));
        h.key(egui::Key::R);
        h.steps(3);
        let grip = h.screen_of(Vec3::new(23.0, 10.0, 7.0));
        h.move_to(grip);
        h.steps(2);
        eprintln!("  hover +X side: {:?}", h.st.hot_handle);
        let to = h.screen_of(Vec3::new(43.0, 10.0, 7.0));
        h.drag(grip, to, 12, true);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        let ob = h.st.doc.object_of(b).and_then(|o| h.st.doc.object(o)).cloned();
        eprintln!("  cube scaled: prim {:?}, stretch kept {:?}", h.st.doc.feature(b).unwrap().prim, ob.map(|o| h.st.doc.is_stretched(o.id)));
        let t0 = std::time::Instant::now();
        let mut d = h.st.doc.clone();
        let (lo, hi) = d.feature(b).unwrap().bounds();
        d.add_round(2.0, false, vec![EdgeRef { faces: [FaceTag { feature: b, sub: 2 }.pack(), FaceTag { feature: b, sub: 4 }.pack()], at: DVec3::new((lo.x + hi.x) * 0.5, hi.y, hi.z) }]);
        h.st.edit("Fillet", |x| *x = d);
        h.settle();
        eprintln!("  fillet 2 mm: {:.0} ms, errors {:?}", t0.elapsed().as_secs_f64() * 1e3, h.st.model.as_ref().map(|m| m.errors.clone()));
        let t0 = std::time::Instant::now();
        let mut d = h.st.doc.clone();
        d.add_shell(nurbs_kernel::Shell { faces: vec![], thickness: 2.0, outward: false }, DVec3::new((lo.x + hi.x) * 0.5, hi.y, 7.0));
        h.st.edit("Shell", |x| *x = d);
        h.settle();
        eprintln!("  shell 2 mm: {:.0} ms, errors {:?}", t0.elapsed().as_secs_f64() * 1e3, h.st.model.as_ref().map(|m| m.errors.clone()));
        h.st.xray = true;
        h.steps(3);
        h.shot("zero-xfreeze-1-cube-scaled-shell");
        h.st.xray = false;
        // a block with a fillet stretched: kept as a stretch, then frozen
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add_round(3.0, false, vec![EdgeRef { faces: [FaceTag { feature: b, sub: 2 }.pack(), FaceTag { feature: b, sub: 4 }.pack()], at: DVec3::new(0.0, 20.0, 10.0) }]);
        h.reset(d, "Block");
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.key(egui::Key::R);
        h.steps(3);
        let grip = h.screen_of(Vec3::new(10.0, 10.0, 0.0));
        h.drag(grip, h.screen_of(Vec3::new(30.0, 10.0, 0.0)), 12, true);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        let ob = h.st.doc.object_of(b).and_then(|o| h.st.doc.object(o)).cloned();
        eprintln!("  block with a fillet scaled: stretch kept {:?}", ob.as_ref().map(|o| h.st.doc.is_stretched(o.id)));
        h.shot("zero-xfreeze-2-stretched");
        let t0 = std::time::Instant::now();
        h.hold(Modifiers::ALT | Modifiers::SHIFT);
        h.key(egui::Key::F);
        h.hold(Modifiers::NONE);
        h.settle();
        let ob = h.st.doc.object_of(b).and_then(|o| h.st.doc.object(o)).cloned();
        eprintln!("  frozen ({:.0} ms): prim {:?}, stretch {:?}, toast {:?}, errors {:?}", t0.elapsed().as_secs_f64() * 1e3, h.st.doc.feature(b).unwrap().prim, ob.map(|o| h.st.doc.is_stretched(o.id)), h.st.toast.as_ref().map(|t| t.text.clone()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-xfreeze-3-frozen");
        // Align onto the world, then the grid
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 20.0, y: 10.0, z: 20.0 }, DVec3::new(13.3, 4.2, -6.7), DQuat::IDENTITY);
        h.reset(d, "Block");
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(13.3, 14.2, -6.7)));
        h.st.begin_align();
        h.steps(3);
        h.shot("zero-xfreeze-4-align-open");
        h.st.align_world(nurbs_app::align::WorldTarget::Origin);
        h.steps(3);
        eprintln!("  align World (centre): origin {:?}", h.st.doc.feature(b).unwrap().origin);
        h.shot("zero-xfreeze-5-align-world");
        h.st.align_cancel();
        h.st.begin_align();
        h.st.align_world(nurbs_app::align::WorldTarget::Grid);
        h.st.align_ok();
        h.steps(3);
        eprintln!("  align Grid (centre): origin {:?}", h.st.doc.feature(b).unwrap().origin);
        // the Front view: a cube drawn where there is no face
        let d = Doc::default();
        h.reset(d, "Empty");
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Front);
        h.steps(3);
        h.key(egui::Key::B);
        let a = h.screen_of(Vec3::new(-10.0, 10.0, 0.0));
        let c = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
        h.drag(a, c, 8, true);
        h.steps(2);
        h.move_to(c + egui::vec2(0.0, -40.0));
        h.steps(2);
        h.click(c + egui::vec2(0.0, -40.0));
        h.settle();
        let f = h.st.doc.features.last().cloned();
        eprintln!("  front view cube: {:?}", f.map(|f| (f.prim, f.origin, f.rot * DVec3::Y)));
        h.shot("zero-xfreeze-6-front-cube");
        // a saved scene (FORME_DOC): every stretched Object frozen, timed
        if let Ok(path) = std::env::var("FORME_DOC") {
            let d: Doc = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
            h.reset(d, "Scene");
            for _ in 0..4 {
                h.settle();
                h.steps(3);
            }
            eprintln!("  scene: errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
            h.shot("zero-xfreeze-7-scene");
            let objs: Vec<u32> = h.st.doc.objects.iter().filter(|o| h.st.doc.is_stretched(o.id)).map(|o| o.id).collect();
            for o in objs {
                h.key(egui::Key::Num1);
                h.st.select_object(o, false);
                let t0 = std::time::Instant::now();
                h.st.freeze_transform();
                h.settle();
                eprintln!("  freeze {o}: {:.0} ms, toast {:?}, errors {:?}", t0.elapsed().as_secs_f64() * 1e3, h.st.toast.as_ref().map(|t| t.text.clone()), h.st.model.as_ref().map(|m| m.errors.clone()));
            }
            h.shot("zero-xfreeze-8-scene-frozen");
        }
    }

    if want("scaled") {
        // Romain 24 nov., 12 h 24: "Tu as l'aprem pour faire des tests de
        // performance, là ça ne fonctionne plus sur un simple Cube qui a
        // été scale". A cube stretched by its side squares (real drags),
        // then modelled: fillets, inset, extrusion, a hole, a move of a
        // face, a shell; its drags and live changes; then the whole Object
        // scaled again (with operations: kept as a stretch), a fillet made
        // on it, Freeze Transform, a fillet again. scaled.txt
        let mut log: Vec<String> = vec![];
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Scaled");
        let side = |h: &mut Harness, from: Vec3, to: Vec3| {
            h.key(egui::Key::Escape);
            h.key(egui::Key::Num1);
            let c = h.st.doc.feature(b).unwrap().centre().as_vec3();
            h.click(h.screen_of(c));
            h.key(egui::Key::R);
            h.steps(3);
            let g = h.screen_of(from);
            h.move_to(g);
            h.steps(2);
            let hot = h.st.hot_handle;
            h.drag(g, h.screen_of(to), 12, true);
            h.settle();
            hot
        };
        let hot = side(&mut h, Vec3::new(10.0, 10.0, 0.0), Vec3::new(30.0, 10.0, 0.0));
        let hot2 = side(&mut h, Vec3::new(10.0, 20.0, 0.0), Vec3::new(10.0, 8.0, 0.0));
        let f = h.st.doc.feature(b).unwrap().clone();
        let ob = h.st.doc.object_of(b).and_then(|o| h.st.doc.object(o)).cloned().unwrap();
        let line = format!("cube scaled by {hot:?} then {hot2:?}: {:?} at {:?}, stretch kept {}", f.prim, f.origin, h.st.doc.is_stretched(ob.id));
        eprintln!("  {line}");
        log.push(line);
        let (lo, hi) = f.bounds();
        let c = (lo + hi) * 0.5;
        let top = FaceTag { feature: b, sub: 2 }.pack();
        let e = |a: i64, bb: i64, at: DVec3| EdgeRef { faces: [a, bb], at };
        let s = |k: u16| FaceTag { feature: b, sub: k }.pack();
        timed(&mut h, &mut log, "Fillet 2 on the 4 top edges", |d| {
            d.add_round(2.0, false, vec![e(top, s(0), DVec3::new(hi.x, hi.y, c.z)), e(top, s(1), DVec3::new(lo.x, hi.y, c.z)), e(top, s(4), DVec3::new(c.x, hi.y, hi.z)), e(top, s(5), DVec3::new(c.x, hi.y, lo.z))])
        });
        let inset = timed(&mut h, &mut log, "Inset 4 on the top", |d| d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::doc::FaceRef { tag: top, at: DVec3::new(c.x, hi.y, c.z) }, inset: 4.0, depth: 0.0, keep: false, draft: 0.0 }));
        timed(&mut h, &mut log, "Extrude its inside 3 down", |d| d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::doc::FaceRef { tag: FaceTag { feature: inset, sub: 1 }.pack(), at: DVec3::new(c.x, hi.y, c.z) }, inset: 0.0, depth: -3.0, keep: true, draft: 0.0 }));
        let hole = timed(&mut h, &mut log, "A hole through it", |d| d.add(Op::Carve, Prim::Cylinder { radius: 2.5, height: 20.0 }, DVec3::new(lo.x + 5.0, -2.0, c.z), DQuat::IDENTITY));
        timed(&mut h, &mut log, "Move its +X face 5 out", |d| {
            let mut t = nurbs_kernel::Tweak::new(vec![nurbs_kernel::Comp::Face(nurbs_kernel::doc::FaceRef { tag: s(0), at: DVec3::new(hi.x, (lo.y + hi.y) * 0.5, c.z) })]).unwrap();
            t.delta = DVec3::new(5.0, 0.0, 0.0);
            d.add_tweak(t)
        });
        h.shot("zero-scaled-1-modelled");
        gizmo_drag(&mut h, &mut log, "drag the Object along X", &[b, hole], Vec3::X, "zero-scaled-2-dragged");
        live_change(&mut h, &mut log, "fillet 2 -> 4 live", |d, t| {
            if let Some(r) = d.features.iter_mut().find_map(|f| f.round.as_mut()) {
                r.size = 2.0 + 2.0 * t;
            }
        });
        // which step a closed shell cannot be made after (each left out)
        if std::env::var("FORME_SHELL_TRY").is_ok() {
            let base = h.st.doc.clone();
            let ids: Vec<u32> = base.features.iter().map(|f| f.id).collect();
            for skip in std::iter::once(None).chain(ids.iter().map(|i| Some(*i))) {
                let mut d = base.clone();
                if let Some(sk) = skip {
                    d.features.retain(|f| f.id != sk);
                }
                d.add_shell(nurbs_kernel::Shell { faces: vec![], thickness: 1.5, outward: false }, DVec3::new(c.x, hi.y, c.z));
                h.st.edit("try", |x| *x = d);
                h.settle();
                eprintln!("  shell without {skip:?}: {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
                h.st.undo();
                h.settle();
            }
        }
        timed(&mut h, &mut log, "Shell 1.5 open at the bottom", |d| d.add_shell(nurbs_kernel::Shell { faces: vec![nurbs_kernel::doc::FaceRef { tag: s(3), at: DVec3::new(c.x + 8.0, lo.y, c.z - 5.0) }], thickness: 1.5, outward: false }, DVec3::new(c.x, hi.y, c.z)));
        // the whole Object scaled again, with its operations: a stretch
        let t0 = Instant::now();
        let (lo2, hi2) = h.st.doc.feature(b).unwrap().bounds();
        let _ = (lo2, hi2);
        let hot3 = side(&mut h, Vec3::new(12.5, 4.0, 10.0), Vec3::new(12.5, 4.0, 25.0));
        let ob = h.st.doc.object_of(b).and_then(|o| h.st.doc.object(o)).cloned().unwrap();
        let line = format!("Object with operations scaled by {hot3:?} along Z: {:.0} ms, stretch kept {}, errors {:?}", t0.elapsed().as_secs_f64() * 1e3, h.st.doc.is_stretched(ob.id), h.st.model.as_ref().map(|m| m.errors.clone()));
        eprintln!("  {line}");
        log.push(line);
        timed(&mut h, &mut log, "Fillet 1 on the stretched Object", |d| d.add_round(1.0, false, vec![e(FaceTag { feature: b, sub: 3 }.pack(), s(0), DVec3::new(hi.x + 5.0, lo.y, c.z))]));
        let toast = h.st.toast.as_ref().map(|t| (t.text.clone(), t.acts.len()));
        eprintln!("  toast {toast:?}");
        log.push(format!("  toast {toast:?}"));
        h.shot("zero-scaled-3-stretched");
        timed_act(&mut h, &mut log, "Freeze Transform", |h| {
            h.st.select_object(ob.id, false);
            h.st.freeze_transform();
        });
        let toast = h.st.toast.as_ref().map(|t| t.text.clone());
        log.push(format!("  toast {toast:?}"));
        eprintln!("  toast {toast:?}");
        h.shot("zero-scaled-4-frozen");
        gizmo_drag(&mut h, &mut log, "drag the frozen Object along Z", &[b, hole], Vec3::Z, "zero-scaled-5-dragged");
        std::fs::write(format!("{}/scaled.txt", h.out), log.join("\n")).ok();
    }

    if want("rescale") {
        // Romain 24 nov., 13 h 09: the Scale made again as a step of its
        // Object. A block with a fillet scaled by its +X side square (a
        // "Scale" step, its faces still flat), Ctrl + Z and Ctrl + Y (the
        // part follows), a Sub cylinder drawn on its scaled top (round),
        // a box drawn on it; Legacy (the shapes take the scale, the fillet
        // keeps its size); a Sub hovered and selected (its volume filled
        // lightly). FORME_DOC: his scene, migrated, a cylinder drawn on it.
        let tg = |f: u32, s: u16| FaceTag { feature: f, sub: s }.pack();
        let bounds = |h: &Harness| -> String {
            let Some(m) = h.st.model.as_ref() else { return "no model".into() };
            let lo = m.positions.iter().fold([f32::MAX; 3], |a, p| [a[0].min(p[0]), a[1].min(p[1]), a[2].min(p[2])]);
            let hi = m.positions.iter().fold([f32::MIN; 3], |a, p| [a[0].max(p[0]), a[1].max(p[1]), a[2].max(p[2])]);
            let r = |v: f32| (v * 10.0).round() / 10.0;
            format!("{:?} to {:?}, {} faces ({} flat), errors {:?}", lo.map(r), hi.map(r), m.faces.len(), m.faces.iter().filter(|f| f.kind == nurbs_kernel::model::SurfKind::Plane).count(), m.errors)
        };
        let steps = |h: &Harness| -> Vec<String> { h.st.doc.features.iter().map(|f| format!("{}{}", f.name, if f.stretch.is_some() { " (scale)" } else { "" })).collect() };
        let round_of = |h: &Harness, id: u32| -> Vec<(nurbs_kernel::model::SurfKind, f64)> {
            h.st.model.as_ref().map(|m| m.faces.iter().filter(|f| f.tag.is_some_and(|t| t.feature == id) && f.kind != nurbs_kernel::model::SurfKind::Plane).map(|f| (f.kind, (f.radius * 1000.0).round() / 1000.0)).collect()).unwrap_or_default()
        };
        let scale_side = |h: &mut Harness, pick: Vec3, from: Vec3, to: Vec3| {
            h.key(egui::Key::Escape);
            h.st.tool = Tool::Select;
            h.key(egui::Key::Num1);
            h.click(h.screen_of(pick));
            h.key(egui::Key::R);
            h.steps(3);
            let g = h.screen_of(from);
            h.move_to(g);
            h.steps(2);
            let hot = h.st.hot_handle;
            h.drag(g, h.screen_of(to), 12, true);
            for _ in 0..3 {
                h.settle();
                h.steps(3);
            }
            hot
        };
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add_round(3.0, false, vec![EdgeRef { faces: [tg(b, 2), tg(b, 4)], at: DVec3::new(0.0, 20.0, 15.0) }]);
        h.reset(d, "Block");
        eprintln!("  before: {}", bounds(&h));
        let hot = scale_side(&mut h, Vec3::new(0.0, 20.0, 0.0), Vec3::new(20.0, 10.0, 0.0), Vec3::new(40.0, 10.0, 0.0));
        eprintln!("  scaled by {hot:?}: steps {:?}, {}", steps(&h), bounds(&h));
        h.shot("zero-rescale-1-scaled");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        eprintln!("  Ctrl + Z: steps {:?}, {}", steps(&h), bounds(&h));
        h.shot("zero-rescale-2-undone");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Y);
        h.hold(Modifiers::NONE);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        eprintln!("  Ctrl + Y: steps {:?}, {}", steps(&h), bounds(&h));
        // a Sub cylinder drawn on the scaled top: round
        h.key(egui::Key::Escape);
        h.st.selection.clear();
        h.st.mode = Op::Carve;
        h.st.tool = Tool::Create(PrimKind::Cylinder);
        let c = h.screen_of(Vec3::new(-15.0, 20.0, -4.0));
        let r = h.screen_of(Vec3::new(-9.0, 20.0, -4.0));
        h.move_to(c);
        h.steps(2);
        h.drag(c, r, 8, true);
        h.steps(2);
        let down = h.screen_of(Vec3::new(-15.0, 8.0, -4.0));
        h.move_to(down);
        h.settle();
        h.shot("zero-rescale-3-cylinder-drawn");
        h.click(down);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        let cyl = h.st.doc.features.last().unwrap().clone();
        eprintln!("  cylinder drawn: {:?} at {:?}, steps {:?}, its faces {:?}, {}", cyl.prim, cyl.origin, steps(&h), round_of(&h, cyl.id), bounds(&h));
        // a box drawn on the scaled top, Add
        h.st.mode = Op::Add;
        h.st.tool = Tool::Create(PrimKind::Box);
        let a = h.screen_of(Vec3::new(5.0, 20.0, -8.0));
        let e = h.screen_of(Vec3::new(20.0, 20.0, 2.0));
        h.move_to(a);
        h.steps(2);
        h.drag(a, e, 10, true);
        h.steps(2);
        let up = h.screen_of(Vec3::new(12.0, 28.0, -3.0));
        h.move_to(up);
        h.settle();
        h.click(up);
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        let bx = h.st.doc.features.last().unwrap().clone();
        eprintln!("  box drawn: {:?} at {:?}, steps {:?}, {}", bx.prim, bx.origin, steps(&h), bounds(&h));
        h.st.tool = Tool::Select;
        h.st.selection.clear();
        h.steps(3);
        h.shot("zero-rescale-4-drawn-on-it");
        // the Sub hovered then selected: its volume filled lightly
        h.key(egui::Key::Num1);
        // the hole's far wall, seen through its mouth
        let eye = h.st.view().eye.as_dvec3();
        let c0 = cyl.origin;
        let away = DVec3::new(c0.x - eye.x, 0.0, c0.z - eye.z).normalize() * 5.0;
        let wall = c0 + away + DVec3::new(0.0, -3.0, 0.0);
        h.move_to(h.screen_of(wall.as_vec3() + Vec3::new(0.0, 0.0, 0.0)));
        h.steps(2);
        h.move_to(h.screen_of(wall.as_vec3()));
        h.steps(3);
        eprintln!("  hover at {wall:?}: {:?} also {:?} (the Sub {})", h.st.hover_feature, h.st.hover_also, cyl.id);
        h.shot("zero-rescale-5-sub-hovered");
        h.st.selection = vec![cyl.id];
        h.steps(3);
        h.shot("zero-rescale-6-sub-selected");
        // Legacy: the shapes take the scale, the fillet keeps its size
        h.st.settings.scale_legacy = true;
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add_round(3.0, false, vec![EdgeRef { faces: [tg(b, 2), tg(b, 4)], at: DVec3::new(0.0, 20.0, 15.0) }]);
        d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, DVec3::new(-8.0, -5.0, 0.0), DQuat::IDENTITY);
        d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: tg(b, 2), at: DVec3::new(10.0, 20.0, -5.0) }, inset: 2.0, depth: -1.0, keep: false, draft: 0.0 });
        h.reset(d, "Legacy");
        h.st.settings.scale_legacy = true;
        let hot = scale_side(&mut h, Vec3::new(0.0, 20.0, 0.0), Vec3::new(20.0, 10.0, 0.0), Vec3::new(40.0, 10.0, 0.0));
        for f in &h.st.doc.features {
            eprintln!("  legacy {hot:?}: {} {:?} at {:?} round {:?} push {:?}", f.name, f.prim, f.origin, f.round.as_ref().map(|r| r.size), f.push.as_ref().map(|p| (p.inset, p.depth)));
        }
        eprintln!("  legacy: {}", bounds(&h));
        h.shot("zero-rescale-7-legacy");
        h.st.settings.scale_legacy = false;
        // his scene (FORME_DOC), migrated: a Sub cylinder drawn on its Cube
        if let Ok(path) = std::env::var("FORME_DOC") {
            let d: Doc = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
            h.reset(d, "Scene");
            for _ in 0..3 {
                h.settle();
                h.steps(3);
            }
            eprintln!("  scene: steps {:?}, {}", steps(&h), bounds(&h));
            h.shot("zero-rescale-8-scene");
            // the Cube's largest flat face seen from the eye
            let eye = h.st.view().eye.as_dvec3();
            let face = h.st.model.as_ref().and_then(|m| {
                m.faces
                    .iter()
                    .filter(|f| f.kind == nurbs_kernel::model::SurfKind::Plane && f.tag.is_some_and(|t| t.feature == 1))
                    .map(|f| (DVec3::from(f.point), DVec3::from(f.normal)))
                    .filter(|(p, n)| n.dot(eye - *p) > 0.0)
                    .max_by(|x, y| x.1.dot((eye - x.0).normalize()).total_cmp(&y.1.dot((eye - y.0).normalize())))
            });
            if let Some((p, n)) = face {
                let t = n.any_orthonormal_vector();
                h.st.mode = Op::Carve;
                h.st.tool = Tool::Create(PrimKind::Cylinder);
                let c = h.screen_of(p.as_vec3());
                let r = h.screen_of((p + t * 12.0).as_vec3());
                h.move_to(c);
                h.steps(2);
                h.drag(c, r, 8, true);
                h.steps(2);
                let down = h.screen_of((p - n * 20.0).as_vec3());
                h.move_to(down);
                h.settle();
                h.click(down);
                for _ in 0..3 {
                    h.settle();
                    h.steps(3);
                }
                let cyl = h.st.doc.features.last().unwrap().clone();
                eprintln!("  scene: cylinder drawn on {p:?} {n:?}: {:?} at {:?}, its faces {:?}, steps {:?}, {}", cyl.prim, cyl.origin, round_of(&h, cyl.id), steps(&h), bounds(&h));
                h.st.tool = Tool::Select;
                h.st.selection = vec![cyl.id];
                h.steps(3);
                h.shot("zero-rescale-9-scene-cylinder");
            }
        }
    }

    if want("project") {
        // Romain 24 nov., 19 h 03: the keys 1 2 3 on his AZERTY keyboard
        // (& é " ') give Vertex, Edge, Face (4 Object); a curve's line in
        // the fillets' yellow and its points three times bigger; Project
        // curve (Maya's Project Curve on Mesh): an open curve drawn on the
        // block's top, drawn on its faces, the piece it parts off extruded;
        // a closed one cutting through, then keeping its inside; the open
        // one cutting a side away. FORME_DOC: his scene, Path 4 projected.
        let mode = |h: &Harness| format!("{:?}", h.st.sel_mode);
        let info = |h: &Harness| -> String {
            let Some(m) = h.st.model.as_ref() else { return "no model".into() };
            format!("{} faces, {} edges, errors {:?}", m.faces.len(), m.edges.len(), m.errors)
        };
        h.reset(test_part(), "Project");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(25.0, 30.0, 20.0));
        h.st.camera.target = Vec3::new(-5.0, 14.0, 4.0);
        h.st.camera.dist *= 0.62;
        h.steps(2);
        for (key, phys, text) in [
            (egui::Key::Num1, egui::Key::Num1, "&"),
            (egui::Key::Num2, egui::Key::Num2, "é"),
            (egui::Key::Num3, egui::Key::Num3, "\""),
            (egui::Key::Quote, egui::Key::Num4, "'"),
            (egui::Key::Num1, egui::Key::Num1, "1"),
        ] {
            h.key_phys(key, phys, text);
            eprintln!("  key {text:?} (physical {phys:?}): {}", mode(&h));
        }
        h.key_phys(egui::Key::Num1, egui::Key::Num1, "&");
        // an open curve on the top: from the −X edge to the slot's edge,
        // in front of the hole
        let t = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 20.0, z));
        h.key(egui::Key::P);
        for (x, z) in [(-20.0, 7.0), (-14.0, 11.0), (-8.0, 9.0)] {
            let q = t(&h, x, z);
            h.move_to(q);
            h.steps(1);
            h.click(q);
        }
        let q = t(&h, -4.0, 11.0);
        h.move_to(q);
        h.steps(2);
        h.shot("zero-project-1-drawing");
        h.click(q);
        h.key(egui::Key::Enter);
        h.settle();
        let open = h.st.doc.features.last().unwrap().clone();
        eprintln!("  open curve {} {:?} points {:?}", open.name, open.prim, open.profile.as_ref().map(|p| p.points.len()));
        // Vertex mode: its points
        h.key_phys(egui::Key::Num2, egui::Key::Num2, "é");
        h.st.selection.clear();
        h.move_to(t(&h, -14.0, 11.0));
        h.steps(3);
        eprintln!("  {}: curve points {}", mode(&h), h.st.curve_points().len());
        h.shot("zero-project-2-points");
        // Object mode, the curve selected: its window's Project section
        h.key_phys(egui::Key::Num1, egui::Key::Num1, "&");
        h.click(t(&h, -14.0, 11.0));
        h.steps(3);
        eprintln!("  selected {:?}", h.st.selection);
        h.shot("zero-project-3-curve-window");
        let pid = h.st.add_project(open.id, false);
        h.settle();
        h.steps(2);
        eprintln!("  projected (draw) {pid:?}: {} ; toast {:?}", info(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-project-4-drawn-on-faces");
        // Face mode: the piece in front of the curve picked, extruded by
        // Shift + drag
        h.key_phys(egui::Key::Quote, egui::Key::Num4, "'");
        h.st.selection.clear();
        let piece = t(&h, -12.0, 13.5);
        h.click(piece);
        h.steps(2);
        eprintln!("  {}: picked {:?}", mode(&h), h.st.face_sel);
        h.shot("zero-project-5-piece-picked");
        h.hold(Modifiers::SHIFT);
        h.drag(piece, piece - egui::vec2(0.0, 60.0), 12, true);
        h.hold(Modifiers::NONE);
        h.settle();
        h.steps(2);
        let push = h.st.doc.features.last().unwrap().clone();
        eprintln!("  extruded: {} {:?}: {}", push.name, push.push.as_ref().map(|p| (p.inset, p.depth)), info(&h));
        h.key_phys(egui::Key::Num1, egui::Key::Num1, "&");
        h.st.selection.clear();
        h.move_to(pos2(560.0, 820.0));
        h.steps(2);
        eprintln!("  state: xray {} hover {:?} also {:?} sel {:?} tool {:?} push {} drag {}", h.st.xray, h.st.hover_feature, h.st.hover_also, h.st.selection, h.st.tool, h.st.push.is_some(), h.st.drag.is_some());
        h.shot("zero-project-6-piece-extruded");
        // a closed curve on the top in front of the boss, cutting through
        h.key(egui::Key::P);
        let first = t(&h, 6.0, 9.0);
        for (x, z) in [(6.0, 9.0), (17.0, 9.0), (17.0, 13.5), (6.0, 13.5)] {
            let q = t(&h, x, z);
            h.move_to(q);
            h.steps(1);
            h.click(q);
        }
        h.move_to(first);
        h.steps(1);
        h.click(first);
        h.settle();
        let closed = h.st.doc.features.last().unwrap().clone();
        eprintln!("  closed curve {} open {:?}", closed.name, closed.profile.as_ref().map(|p| p.open));
        let cid = h.st.add_project(closed.id, true);
        h.settle();
        h.steps(2);
        eprintln!("  cut through {cid:?}: {}", info(&h));
        h.shot("zero-project-7-closed-cut");
        if let Some(cid) = cid {
            let p = h.st.doc.feature(cid).and_then(|f| f.project.clone()).unwrap();
            h.st.set_project(cid, nurbs_kernel::Project { flip: true, ..p });
            h.settle();
            h.steps(2);
            eprintln!("  inside kept: {}", info(&h));
            h.shot("zero-project-8-inside-kept");
            h.hold(Modifiers::CTRL);
            h.key(egui::Key::Z);
            h.hold(Modifiers::NONE);
            h.settle();
        }
        // the open curve's projection made a cut: a side taken away
        if let Some(pid) = pid {
            let p = h.st.doc.feature(pid).and_then(|f| f.project.clone()).unwrap();
            h.st.set_project(pid, nurbs_kernel::Project { cut: true, ..p.clone() });
            h.st.selection = vec![pid];
            h.settle();
            h.steps(2);
            eprintln!("  open curve cuts: {} names {:?}", info(&h), h.st.doc.feature(pid).map(|f| f.name.clone()));
            h.shot("zero-project-9-open-cut");
            h.st.set_project(pid, nurbs_kernel::Project { cut: true, flip: true, ..p });
            h.settle();
            h.steps(2);
            eprintln!("  the other side: {}", info(&h));
            h.shot("zero-project-10-open-cut-flipped");
        }
        // his scene: Path 4 drawn on the Cube, then cutting it
        if let Ok(path) = std::env::var("FORME_DOC") {
            let d: Doc = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
            h.reset(d, "Scene");
            for _ in 0..3 {
                h.settle();
                h.steps(3);
            }
            let name = std::env::var("FORME_CURVE").unwrap_or_else(|_| "Path 4".into());
            let curve = h.st.doc.features.iter().find(|f| f.name == name).map(|f| f.id);
            eprintln!("  scene: {} ; {name} = {curve:?}", info(&h));
            if let Some(c) = curve {
                h.st.selection = vec![c];
                h.steps(3);
                h.shot("zero-project-11-scene-curve");
                let pid = h.st.add_project(c, false);
                h.settle();
                h.steps(2);
                eprintln!("  scene drawn {pid:?}: {}", info(&h));
                h.st.selection.clear();
                h.steps(2);
                h.shot("zero-project-12-scene-drawn");
                if let Some(pid) = pid {
                    h.st.selection = vec![pid];
                    let p = h.st.doc.feature(pid).and_then(|f| f.project.clone()).unwrap();
                    h.st.set_project(pid, nurbs_kernel::Project { cut: true, ..p });
                    h.settle();
                    h.steps(2);
                    eprintln!("  scene cut: {}", info(&h));
                    h.shot("zero-project-13-scene-cut");
                }
            }
        }
    }

    if want("sym-project") {
        // Romain 25 nov., 6 h 17: "Sur la scène ouverte j'ai cut avec la
        // spline mais ça ne prend pas le miroir / En miroir un point au
        // milieu de la coupe doit fusionner, actuellement ça casse la
        // symétrie / … la touche petit 2 … : faut bien object mode / Quand
        // on direct fillet un point cacher le Gizmo". A block with its own
        // symmetry across its Z, an open curve in front of it drawn on its
        // faces: the drawing on its back too; its symmetry across X: the
        // curve and its image crossing on the plane; a corner pulled to the
        // middle of its edge with its image: one vertex; a point of the
        // drawing pulled out, both sides. FORME_DOC: his scene (its
        // Project 2 and 3, the same drawing again, left out).
        let mode = |h: &Harness| format!("{:?}", h.st.sel_mode);
        let info = |h: &Harness| -> String {
            let Some(m) = h.st.model.as_ref() else { return "no model".into() };
            format!("{} faces, {} edges, errors {:?}", m.faces.len(), m.edges.len(), m.errors)
        };
        let doc: Doc = match std::env::var("FORME_DOC") {
            Ok(path) => serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap(),
            Err(_) => serde_json::from_str(r#"{"version":1,"next_id":22,"features":[
                {"id":12,"name":"Cube","op":"Add","prim":{"kind":"Box","x":119.6554,"y":203.6433,"z":32.6572},"origin":[-6.0825,0.0,16.90387],"rot":[0,0,0,1],"visible":true,"material":0,"sym":{"axis":2}},
                {"id":16,"name":"Path","op":"Add","prim":{"kind":"Path","x":137.9733,"z":116.5667},"origin":[11.9721,41.6156,40.2026],"rot":[0.7071067811865475,0,0,0.7071067811865475],"visible":true,"material":0,"profile":{"points":[[0.5,-0.5],[0.0559,-0.3447],[-0.3487,0.2154],[-0.5,0.5]],"smooth":[false,false,false,false],"corner":[0.0,57.1,56.0,0.0],"open":true}},
                {"id":21,"name":"Project","op":"Add","prim":{"kind":"Box","x":0,"y":0,"z":0},"origin":[8.47,45.84,40.2],"rot":[0,0,0,1],"visible":true,"material":0,"project":{"curve":16,"cut":false,"flip":false,"shapes":[12]}}]}"#).unwrap(),
        };
        let mut doc = doc;
        doc.features.retain(|f| f.id != 22 && f.id != 23);
        h.reset(doc, "Scene");
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        eprintln!("  sym Z: {}", info(&h));
        let look = |h: &mut Harness, yaw: f32, pitch: f32, dist: f32| {
            h.st.camera.yaw = yaw;
            h.st.camera.pitch = pitch;
            h.st.camera.target = Vec3::new(-6.0, 100.0, 17.0);
            h.st.camera.dist = dist;
            h.steps(3);
        };
        look(&mut h, 0.55, 0.25, 520.0);
        h.shot("zero-symproj-1-front");
        look(&mut h, 0.55 + std::f32::consts::PI, 0.25, 520.0);
        h.shot("zero-symproj-2-back-mirrored");
        // its symmetry across its X instead: the curve's image crosses it
        // on the plane, one point there
        let cube = h.st.doc.features.iter().find(|f| f.sym.is_some()).map(|f| f.id);
        if let Some(c) = cube {
            h.st.edit("Symmetry", |d| d.feature_mut(c).unwrap().sym.as_mut().unwrap().axis = 0);
            h.settle();
            h.steps(3);
            eprintln!("  sym X: {}", info(&h));
            look(&mut h, 0.0, 0.0, 480.0);
            h.shot("zero-symproj-3-sym-x-crossing");
            h.st.edit("Symmetry", |d| d.feature_mut(c).unwrap().sym.as_mut().unwrap().axis = 2);
            h.settle();
            h.steps(3);
        }
        // the corner pulled down to the middle of its edge (the plane): it
        // and its image one vertex
        let at = h.st.doc.feature(cube.unwrap_or(12)).map(|f| {
            let (lo, hi) = f.bounds();
            (DVec3::new(hi.x, lo.y, hi.z), 0.5 * (lo.z + hi.z) - hi.z)
        });
        if let Some((corner, dz)) = at {
            look(&mut h, 1.15, 0.12, 380.0);
            h.st.camera.target = Vec3::new(corner.x as f32, 40.0, 17.0);
            h.steps(3);
            h.shot("zero-symproj-4-corner-before");
            let mut t = nurbs_kernel::Tweak::new(vec![nurbs_kernel::Comp::Vertex(corner)]).unwrap();
            t.delta = DVec3::new(0.0, 0.0, dz);
            h.st.edit("Move vertex", |d| {
                d.add_tweak(t);
            });
            h.settle();
            h.steps(3);
            let near = h.st.model.as_ref().map(|m| {
                let mut v: Vec<[f32; 3]> = m.edges.iter().flat_map(|e| [e.pts.first().copied(), e.pts.last().copied()]).flatten().filter(|p| (p[0] - corner.x as f32).abs() < 0.05 && p[1].abs() < 0.05).collect();
                v.sort_by(|a, b| a[2].total_cmp(&b[2]));
                v.dedup_by(|a, b| (a[2] - b[2]).abs() < 1e-3);
                v
            });
            eprintln!("  corner moved {dz:.3}: {} ; vertices left on that edge {near:?}", info(&h));
            h.key_phys(egui::Key::Num2, egui::Key::Num2, "é");
            h.steps(2);
            h.shot("zero-symproj-5-corner-merged");
            h.key_phys(egui::Key::Num1, egui::Key::Num1, "&");
            // a point of the drawing (where it meets the block's side)
            // pulled out of the face: both sides (the corner put back first)
            h.st.undo_doc();
            h.settle();
            h.steps(2);
            let side = h.st.model.as_ref().and_then(|m| {
                let same = |e: &nurbs_kernel::model::Edge| e.faces[0] >= 0 && e.faces[1] >= 0 && m.faces[e.faces[0] as usize].tag == m.faces[e.faces[1] as usize].tag;
                m.edges.iter().filter(|e| same(e)).flat_map(|e| [e.pts.first().copied(), e.pts.last().copied()]).flatten().filter(|p| (p[0] - corner.x as f32).abs() < 0.05 && p[1] > 1.0).max_by(|a, b| a[2].total_cmp(&b[2]))
            });
            if let Some(p) = side {
                let mut t = nurbs_kernel::Tweak::new(vec![nurbs_kernel::Comp::Vertex(DVec3::new(p[0] as f64, p[1] as f64, p[2] as f64))]).unwrap();
                t.delta = DVec3::new(0.0, 0.0, 14.7);
                h.st.edit("Move vertex", |d| {
                    d.add_tweak(t);
                });
                h.settle();
                h.steps(3);
                eprintln!("  point {p:?} pulled 14.7 out: {}", info(&h));
                look(&mut h, 1.0, 0.3, 560.0);
                h.shot("zero-symproj-6-point-pulled");
            }
        }
        // the key left of 1 (AZERTY's ²) gives Object mode
        h.key_phys(egui::Key::Num3, egui::Key::Num3, "\"");
        eprintln!("  é: {}", mode(&h));
        h.key_phys(egui::Key::Backtick, egui::Key::Backtick, "²");
        eprintln!("  ²: {}", mode(&h));
        // a direct fillet on a curve's corner: no gizmo while it is dragged
        // (another point of the curve picked, its gizmo shown, then the
        // corner dragged)
        let corner = h.st.doc.features.iter().filter(|f| f.is_path() && f.profile.as_ref().is_some_and(|p| p.open && p.points.len() >= 4 && p.corner.iter().any(|c| *c > 0.0))).min_by(|a, b| a.rot.angle_between(DQuat::IDENTITY).total_cmp(&b.rot.angle_between(DQuat::IDENTITY))).cloned();
        if let Some(c) = corner {
            let pr = c.profile.clone().unwrap();
            let i = (1..pr.points.len() - 1).max_by(|a, b| pr.corner[*a].abs().total_cmp(&pr.corner[*b].abs())).unwrap_or(1);
            let w = nurbs_app::surfaces::path_point_pos(&c, i).unwrap_or(c.origin);
            let other = nurbs_app::surfaces::path_point_pos(&c, 0).unwrap_or(c.origin);
            look(&mut h, 0.2, 1.0, 420.0);
            h.st.camera.target = w.as_vec3();
            h.steps(3);
            h.key_phys(egui::Key::Num2, egui::Key::Num2, "é");
            h.key(egui::Key::W);
            h.steps(2);
            let q = h.screen_of(w.as_vec3());
            h.click(h.screen_of(other.as_vec3()));
            h.steps(2);
            eprintln!("  {} picked {:?} (gizmo {:?})", c.name, h.st.vert_sel, h.st.gizmo);
            h.shot("zero-symproj-7-corner-picked");
            h.drag(q, q + egui::vec2(40.0, 30.0), 10, false);
            h.steps(2);
            eprintln!("  fillet dragged: round drag {}", h.st.round_drag.is_some());
            h.shot("zero-symproj-8-corner-fillet-no-gizmo");
            h.press(q + egui::vec2(40.0, 30.0), false);
            h.settle();
            h.steps(2);
            eprintln!("  after: {}", info(&h));
        }
    }

    if want("intersect") {
        // Boolean Intersection and CARVE named SUB (Romain 24 nov., 5 h 45:
        // "Il y avait pas un mode Boolean Intersection? Appelle SUB à la
        // place de CARVE"): a block, a cylinder across it made Intersect;
        // the top bar's three modes; then History off turned on with a block
        // already inset: "Fold them" folds it
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let cy = d.add(Op::Add, Prim::Cylinder { radius: 12.0, height: 60.0 }, DVec3::new(-30.0, 10.0, 0.0), DQuat::from_rotation_z(-std::f64::consts::FRAC_PI_2));
        h.reset(d, "Block");
        h.shot("zero-intersect-1-added");
        h.key(egui::Key::Num1);
        h.st.selection = vec![cy];
        h.steps(2);
        // the top bar's INTERSECT segment, as a click would
        h.st.set_ops(&[cy], Op::Intersect);
        for _ in 0..4 {
            h.settle();
            h.steps(3);
        }
        let m = h.st.model.as_ref();
        eprintln!("  intersect: faces {:?}, errors {:?}", m.map(|m| m.faces.len()), m.map(|m| m.errors.clone()));
        h.shot("zero-intersect-2-intersect");
        h.st.set_ops(&[cy], Op::Carve);
        for _ in 0..4 {
            h.settle();
            h.steps(3);
        }
        h.shot("zero-intersect-3-sub");
        // History off turned on with an inset made before
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::doc::FaceRef { tag: FaceTag { feature: b, sub: 2 }.pack(), at: DVec3::new(0.0, 20.0, 0.0) }, inset: 3.0, depth: -4.0, keep: false, draft: 0.0 });
        h.reset(d, "Block");
        for _ in 0..3 {
            h.settle();
            h.steps(3);
        }
        h.st.settings.history_off = true;
        eprintln!("  foldable: {:?}", h.st.foldable_elements());
        h.st.fold_all_history();
        for _ in 0..6 {
            h.settle();
            h.steps(3);
        }
        eprintln!("  folded: {:?}, toast {:?}", h.st.doc.features.iter().map(|f| format!("{}{}", f.name, if f.frozen.is_some() { " (one solid)" } else { "" })).collect::<Vec<_>>(), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-intersect-4-folded");
    }

    if want("normal") {
        // The move along the picked components' normals (Maya's Axis
        // Orientation Normal; Romain 23 nov., 22 h 05: "un transformTool
        // comme dans Maya qui déplace une sélection par rapport à ces
        // normal"; 24 nov., 8 h 34: as Maya's Mesh > Transform, T): a face of a block turned 30°, its gizmo along
        // its normal, dragged; then three faces dragged along N, each along
        // its own
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::from_rotation_y(0.5) * DQuat::from_rotation_z(0.3));
        h.reset(d, "Block");
        let tweaks = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), [t.delta.x, t.delta.y, t.delta.z].map(|v| (v * 100.0).round() / 100.0)))).collect::<Vec<_>>();
        let face_at = |h: &Harness, local: DVec3| -> Pos2 {
            let f = &h.st.doc.features[0];
            h.screen_of((f.origin + f.rot * local).as_vec3())
        };
        h.key(egui::Key::F11);
        h.click(face_at(&h, DVec3::new(-8.0, 20.0, 0.0)));
        h.key(egui::Key::T);
        h.steps(3);
        h.shot("zero-normal-1-gizmo");
        let drag_n = |h: &mut Harness, mm: f32, shot: &str| {
            let Some(pivot) = h.st.pivot() else { return };
            let pivot = pivot.as_vec3();
            let axis = h.st.gizmo_rot().as_quat() * Vec3::Y;
            let v = h.st.view();
            let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
            let a = h.screen_of(pivot + axis * k * 0.8);
            let b = h.screen_of(pivot + axis * (k * 0.8 + mm));
            h.move_to(a);
            h.steps(2);
            eprintln!("  hot {:?}", h.st.hot_handle);
            h.drag(a, b, 10, false);
            h.steps(2);
            h.shot(&format!("{shot}-drag"));
            h.press(b, false);
            h.settle();
            h.steps(3);
        };
        drag_n(&mut h, 6.0, "zero-normal-2");
        eprintln!("  one face along its normal: {:?}, errors {:?}", tweaks(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-normal-3-moved");
        h.st.undo();
        h.settle();
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(face_at(&h, DVec3::new(20.0, 10.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(face_at(&h, DVec3::new(0.0, 20.0, 0.0)));
        h.click(face_at(&h, DVec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::NONE);
        h.key(egui::Key::T);
        h.steps(3);
        eprintln!("  picked {}", h.st.face_sel.len());
        h.shot("zero-normal-4-three");
        drag_n(&mut h, 5.0, "zero-normal-5");
        eprintln!("  three faces along N: {:?}, errors {:?}", tweaks(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-normal-6-moved");
    }

    if want("open-cached") {
        // A long scene opened again (Romain 23 nov., 22 h 05: "Quand
        // j'ouvre la scene très longue à tout rebuild"): the kernel's model
        // of the last time shown at once (`show_saved_model`), the kernel
        // building meanwhile. FORME_DOC = a scene (else the test part);
        // FORME_DOCS sets where the cache goes.
        let d = match std::env::var("FORME_DOC") {
            Ok(p) => Doc::from_json(&std::fs::read_to_string(p).unwrap()).unwrap(),
            Err(_) => test_part(),
        };
        h.reset(d.clone(), "Scene");
        h.st.keep_model();
        std::thread::sleep(Duration::from_millis(1500));
        // the app started again on it
        let t0 = Instant::now();
        h.st = AppState::new(d, "Scene", Kernel::start(kernel_exe()));
        h.st.show_saved_model();
        h.st.frame_all();
        h.steps(2);
        eprintln!("  shown after {:.0} ms: {} faces", t0.elapsed().as_secs_f64() * 1e3, h.st.model.as_ref().map_or(0, |m| m.faces.len()));
        h.shot("zero-open-1-at-once");
        h.settle();
        eprintln!("  built after {:.1} s: {} faces", t0.elapsed().as_secs_f64(), h.st.model.as_ref().map_or(0, |m| m.faces.len()));
        h.shot("zero-open-2-built");
    }

    if want("extrude-live") {
        // An Extrude of several faces dragged by its arrow (Romain 23 nov.,
        // 22 h 05: "je fait une extrude sur 4 face ici et ça lag"): the
        // ends drawn moved at once and the walls stretched while the kernel
        // works (`push_preview`), the kernel making them in one boolean
        // (`push_batch`). FORME_DOC = a scene, FORME_PUSHES = its ids (else
        // the extrusions at its end); else a block with four extruded faces.
        let d = match std::env::var("FORME_DOC") {
            Ok(p) => Doc::from_json(&std::fs::read_to_string(p).unwrap()).unwrap(),
            Err(_) => {
                let mut d = Doc::default();
                let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
                for (sub, at) in [(0u16, DVec3::new(20.0, 10.0, 0.0)), (1, DVec3::new(-20.0, 10.0, 0.0)), (2, DVec3::new(0.0, 20.0, 0.0)), (4, DVec3::new(0.0, 10.0, 15.0))] {
                    let face = nurbs_kernel::FaceRef { tag: FaceTag { feature: b, sub }.pack(), at };
                    d.add_push(nurbs_kernel::Push { face, inset: 3.0, depth: 4.0, keep: false, draft: 0.0 });
                }
                d
            }
        };
        let t0 = Instant::now();
        h.reset(d, "Extrudes");
        h.settle();
        eprintln!("  built in {:.2} s", t0.elapsed().as_secs_f64());
        let ids: Vec<u32> = std::env::var("FORME_PUSHES").ok().map(|v| v.split(',').filter_map(|w| w.parse().ok()).collect()).unwrap_or_else(|| {
            let fs = &h.st.doc.features;
            let k = fs.iter().rposition(|f| f.push.as_ref().is_none_or(|p| p.depth.abs() < 1e-6)).map_or(0, |k| k + 1);
            fs[k..].iter().map(|f| f.id).collect()
        });
        h.key(egui::Key::F11);
        h.st.selection = ids.clone();
        h.key(egui::Key::F);
        h.settle();
        h.st.camera.dist *= 1.8;
        h.st.camera.yaw += 0.5;
        h.steps(3);
        if let Some(hs) = h.st.push_handles() {
        h.shot("zero-extrude-live-1-selected");
        let grab = hs.base + (hs.tip - hs.base) * 0.6;
        let (a, b) = (h.screen_of(grab.as_vec3()), h.screen_of((grab + hs.n * 6.0).as_vec3()));
        h.move_to(a);
        h.steps(2);
        h.press(a, true);
        let mut seen = h.st.model_gen;
        let (mut answers, mut previewed, mut worst) = (0, 0, 0.0f64);
        let n = 40;
        for i in 1..=n {
            h.pending.push(Event::PointerMoved(a + (b - a) * (i as f32 / n as f32)));
            let t = h.frame_timed();
            worst = worst.max(t.iter().sum());
            if h.st.push_preview().is_some() {
                previewed += 1;
            }
            if h.st.model_gen != seen {
                seen = h.st.model_gen;
                answers += 1;
            }
            if i == 20 {
                eprintln!("  frame 20: preview {}", h.st.push_preview().is_some());
                h.shot("zero-extrude-live-2-drag");
            }
            std::thread::sleep(Duration::from_millis(16));
        }
        // held still at the end: drawn from the preview at once, then the
        // kernel's model of the same depth
        h.steps(1);
        eprintln!("  held: preview {}", h.st.push_preview().is_some());
        h.shot("zero-extrude-live-3-held-preview");
        for _ in 0..400 {
            if h.st.push_preview().is_none() {
                break;
            }
            h.steps(1);
            std::thread::sleep(Duration::from_millis(10));
        }
        h.steps(2);
        h.shot("zero-extrude-live-4-held-built");
        h.press(b, false);
        eprintln!("  {n} frames: {previewed} drawn from the preview, {answers} kernel answers, worst frame {worst:.1} ms");
        h.settle();
        h.steps(3);
        let depths: Vec<(String, f64)> = ids.iter().filter_map(|id| h.st.doc.feature(*id).and_then(|f| Some((f.name.clone(), (f.push.as_ref()?.depth * 100.0).round() / 100.0)))).collect();
        eprintln!("  depths {depths:?}, errors {:?}", h.st.model.as_ref().map(|m| m.errors.len()));
        h.shot("zero-extrude-live-5-done");
        } else {
            eprintln!("  no handles for {ids:?}");
        }
    }

    if want("direct") {
        // Shift + drag on a picked face: extrude; Ctrl + drag: inset;
        // Shift + drag on a picked edge: the edge pulled out
        h.reset(test_part(), "Test part");
        h.key(egui::Key::F11);
        let side = h.screen_of(Vec3::new(20.0, 8.0, 2.0));
        h.click(side);
        let out = h.screen_of(Vec3::new(26.0, 8.0, 2.0));
        h.hold(Modifiers::SHIFT);
        h.press(side, true);
        for i in 1..=10 {
            h.move_to(side + (out - side) * (i as f32 / 10.0));
        }
        h.steps(2);
        h.shot("zero-direct-1-extrude-drag");
        h.press(out, false);
        h.hold(Modifiers::NONE);
        h.settle();
        let pushes = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.push.as_ref().map(|p| (f.name.clone(), p.inset, p.depth))).collect::<Vec<_>>();
        eprintln!("  after Shift drag {:?} errors {:?}", pushes(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-direct-2-extruded");
        // the front face, Ctrl + drag: an inset
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let front = h.screen_of(Vec3::new(10.0, 7.0, 15.0));
        h.click(front);
        h.steps(40);
        // off the gizmo sitting where the face was clicked (Ctrl on it moves
        // it without snapping)
        let front = h.screen_of(Vec3::new(-8.0, 5.0, 15.0));
        h.hold(Modifiers::CTRL);
        h.press(front, true);
        for i in 1..=10 {
            h.move_to(front + egui::vec2(3.0 * i as f32, 0.0));
        }
        h.steps(2);
        h.shot("zero-direct-3-inset-drag");
        h.press(front + egui::vec2(30.0, 0.0), false);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  after Ctrl drag {:?} errors {:?}", pushes(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-direct-4-inset");
        // an edge of a plain block (the faces round a moved edge must have
        // no hole): its top front edge, Shift + drag up
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Block");
        h.key(egui::Key::F10);
        // (on the gizmo's X arrow, which lies along the edge: Shift still
        // pulls the edge; -14 is under the Edge window now)
        let e = h.screen_of(Vec3::new(8.0, 20.0, 15.0));
        h.click(e);
        // past the double-click time (a press there picked the edge's loop)
        h.steps(40);
        eprintln!("  edges picked {:?}", h.st.edge_sel);
        h.hold(Modifiers::SHIFT);
        h.press(e, true);
        for i in 1..=10 {
            h.move_to(e + egui::vec2(0.0, -14.0 * i as f32));
        }
        h.steps(2);
        h.shot("zero-direct-5-edge-drag");
        h.press(e + egui::vec2(0.0, -140.0), false);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  edge {:?} errors {:?}", h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.delta))).collect::<Vec<_>>(), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-direct-6-edge");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("quick-extrude") {
        // Romain 20 nov., 11 h 54: "Une Edge ou une Face > Shift + Drag"
        // (the move gizmo sits on the picked face: the press lands on it),
        // and "Q, W ou Entrée valide l'opération et sort du tool"
        h.reset(test_part(), "Test part");
        h.settle();
        h.key(egui::Key::W);
        h.key(egui::Key::F11);
        let side = h.screen_of(Vec3::new(20.0, 8.0, 2.0));
        h.click(side);
        h.settle();
        eprintln!("  picked {:?} gizmo {:?} hot {:?}", h.st.face_sel.len(), h.st.gizmo, h.st.hot_handle);
        let out = h.screen_of(Vec3::new(27.0, 8.0, 2.0));
        h.hold(Modifiers::SHIFT);
        h.drag(side, out, 10, false);
        h.steps(2);
        h.shot("zero-quick-1-shift-drag");
        h.press(out, false);
        h.hold(Modifiers::NONE);
        h.settle();
        let pushes = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.push.as_ref().map(|p| (f.name.clone(), (p.depth * 100.0).round() / 100.0))).collect::<Vec<_>>();
        let tweaks = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.delta))).collect::<Vec<_>>();
        eprintln!("  Shift drag on the gizmo: pushes {:?} moves {:?}", pushes(&h), tweaks(&h));
        // Ctrl + E on the front face, then W: kept as it is, back to Select
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        let front = h.screen_of(Vec3::new(10.0, 7.0, 15.0));
        h.click(front);
        h.move_to(front);
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::E);
        h.hold(Modifiers::NONE);
        for i in 1..=8 {
            h.move_to(front + egui::vec2(0.0, 6.0 * i as f32));
        }
        h.steps(2);
        h.shot("zero-quick-2-extrude-live");
        h.key(egui::Key::W);
        h.settle();
        eprintln!("  W during the extrusion: tool {:?} push {} pushes {:?}", h.st.tool, h.st.push.is_some(), pushes(&h));
        h.shot("zero-quick-3-w-kept");
        // a Sketch of three points, then Q: closed and made (no height
        // yet: its base's smaller side)
        h.key(egui::Key::L);
        for at in [Vec3::new(-18.0, 20.0, -13.0), Vec3::new(-6.0, 20.0, -13.0), Vec3::new(-12.0, 20.0, -7.0)] {
            let p = h.screen_of(at);
            h.move_to(p);
            h.click(p);
        }
        eprintln!("  sketch before Q: tool {:?} points {:?}", h.st.tool, h.st.sketch.as_ref().map(|k| k.pts.len()));
        h.key(egui::Key::Q);
        h.settle();
        eprintln!("  Q in a sketch: tool {:?} sketch {} creation {} last {:?}", h.st.tool, h.st.sketch.is_some(), h.st.creation.is_some(), h.st.doc.features.last().map(|f| (f.name.clone(), f.prim.clone())));
        h.shot("zero-quick-4-sketch-q");
        // a Cube in its height phase, Enter: kept at that height
        h.key(egui::Key::Escape);
        h.key(egui::Key::B);
        let a = h.screen_of(Vec3::new(28.0, 0.0, -28.0));
        let b = h.screen_of(Vec3::new(42.0, 0.0, -14.0));
        h.drag(a, b, 8, true);
        for i in 1..=6 {
            h.move_to(b + egui::vec2(0.0, -8.0 * i as f32));
        }
        h.steps(2);
        eprintln!("  before Enter: tool {:?} creation {:?} a {a:?} b {b:?}", h.st.tool, h.st.creation.as_ref().map(|c| (c.phase, c.height)));
        h.key(egui::Key::Enter);
        h.settle();
        eprintln!("  Enter in the height: tool {:?} creation {} last {:?}", h.st.tool, h.st.creation.is_some(), h.st.doc.features.last().map(|f| (f.name.clone(), f.prim.clone())));
        h.shot("zero-quick-5-cube-enter");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("scale") {
        // R: the classic gizmo again (Romain 21 nov., 0 h 11: "oublie la box
        // à poignées et reviens au classique"): a cube per axis of the
        // shape's own frame, the centre for all three; then picked faces
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add(Op::Add, Prim::Box { x: 10.0, y: 10.0, z: 10.0 }, DVec3::new(-45.0, 0.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Scale");
        h.settle();
        h.st.selection = vec![b];
        h.key(egui::Key::R);
        h.settle();
        let say = |h: &Harness, what: &str| {
            let f = h.st.doc.feature(b).unwrap();
            eprintln!("  {what}: {:?} at {:?} readout {:?}", f.prim, f.origin, h.st.gizmo_readout);
        };
        // where the gizmo's cube along an axis is on screen, and a point
        // further along it
        let tip = |h: &Harness, a: usize, far: f32| {
            let pivot = h.st.pivot().unwrap().as_vec3();
            let v = h.st.view();
            let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
            (h.screen_of(pivot + Vec3::AXES[a] * k), h.screen_of(pivot + Vec3::AXES[a] * k * far))
        };
        let (g, out) = tip(&h, 2, 1.5);
        h.move_to(g);
        h.steps(2);
        eprintln!("  hot {:?}", h.st.hot_handle);
        h.shot("zero-scale-1-hover");
        h.drag(g, out, 10, false);
        h.steps(2);
        say(&h, "the Z cube dragged out");
        h.shot("zero-scale-2-axis");
        h.press(out, false);
        h.settle();
        say(&h, "let go");
        // the centre: to the right, bigger all round
        let c = h.screen_of(h.st.pivot().unwrap().as_vec3());
        h.move_to(c);
        h.steps(2);
        eprintln!("  hot {:?}", h.st.hot_handle);
        h.drag(c, c + vec2(60.0, 0.0), 10, false);
        h.steps(2);
        say(&h, "the centre dragged right");
        h.shot("zero-scale-3-all");
        h.press(c + vec2(60.0, 0.0), false);
        h.settle();
        say(&h, "let go");
        // Face mode: the block's top picked, R, its X cube pulled out: the
        // face scaled round its middle
        h.key(egui::Key::F11);
        let (_, hi) = h.st.doc.feature(b).unwrap().bounds();
        let top = h.screen_of(Vec3::new(hi.x as f32 * 0.3, hi.y as f32, hi.z as f32 * 0.3));
        h.click(top);
        h.key(egui::Key::R);
        h.settle();
        eprintln!("  faces {} gizmo {:?} cage drawn: no", h.st.face_sel.len(), h.st.gizmo);
        let (g, out) = tip(&h, 0, 0.6);
        h.move_to(g);
        h.steps(2);
        eprintln!("  hot {:?}", h.st.hot_handle);
        h.shot("zero-scale-4-face");
        h.drag(g, out, 10, false);
        h.steps(2);
        h.shot("zero-scale-5-face-drag");
        h.press(out, false);
        h.settle();
        eprintln!("  scale faces {:?} errors {:?}", h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.scale, t.delta, t.about))).collect::<Vec<_>>(), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-scale-6-face-done");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("knife-chain") {
        // Romain 20 nov., 12 h 09: a point (an edge's end or middle) catches
        // first within 12 points; the cut goes on from its last point
        h.reset(test_part(), "Test part");
        h.settle();
        h.key(egui::Key::S);
        let corner = h.screen_of(Vec3::new(-20.0, 20.0, 15.0));
        h.move_to(corner + egui::vec2(7.0, 6.0));
        h.steps(2);
        eprintln!("  9 points from the corner, nothing held: hover {:?} point {}", h.st.knife_hover, h.st.knife_hover_point);
        // since 25 nov. only with Shift held
        h.hold(Modifiers::SHIFT);
        h.steps(2);
        eprintln!("  9 points from the corner, Shift: hover {:?} point {}", h.st.knife_hover, h.st.knife_hover_point);
        let pp = corner + egui::vec2(7.0, 6.0);
        if let Some(m) = h.st.model.clone() {
            for (i, e) in m.edges.iter().enumerate() {
                let (a, b) = (Vec3::from(e.pts[0]), Vec3::from(*e.pts.last().unwrap()));
                if a.distance(Vec3::new(-20.0, 20.0, 15.0)) < 1.0 || b.distance(Vec3::new(-20.0, 20.0, 15.0)) < 1.0 {
                    eprintln!("    edge {i} {a:?} -> {b:?} seam {} n {} screen {:?} {:?}", e.seam, e.pts.len(), h.st.view().project(a), h.st.view().project(b));
                }
            }
        }
        eprintln!("  knife_point {:?} hidden {} corner on screen {:?} pointer {:?}", h.st.knife_point([pp.x, pp.y]), h.st.hidden(Vec3::new(-20.0, 20.0, 15.0)), corner, pp);
        h.shot("zero-knife-chain-1-catch");
        h.hold(Modifiers::NONE);
        let pts = [Vec3::new(-20.0, 15.0, 15.0), Vec3::new(-12.0, 0.0, 15.0), Vec3::new(20.0, 6.0, 15.0)];
        for (i, at) in pts.iter().enumerate() {
            let p = h.screen_of(*at);
            h.move_to(p);
            h.steps(2);
            h.click(p);
            h.settle();
            let next = pts.get(i + 1).map(|q| h.screen_of(*q)).unwrap_or(p + egui::vec2(0.0, -60.0));
            h.move_to(p + (next - p) * 0.6);
            h.steps(2);
            eprintln!("  click {i}: knife {:?} last {:?} tool {:?}", h.st.knife, h.st.knife_last(), h.st.tool);
            h.shot(&format!("zero-knife-chain-{}-after-{i}", i + 2));
        }
        h.key(egui::Key::Enter);
        h.settle();
        for f in h.st.doc.features.iter().filter(|f| f.cut.is_some()) {
            let k = f.cut.as_ref().unwrap();
            eprintln!("  {} {} points {:?} lines", f.name, k.pts.len(), k.segs);
        }
        eprintln!("  Enter: tool {:?} faces {} errors {:?}", h.st.tool, h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-knife-chain-5-done");
    }

    if want("inset") {
        // insets that failed before 19 nov.: the top left of the hole (1 mm
        // from the slot), the top round the boss (the boss crosses its
        // border), a pocket; then one too wide that stops
        let mut d = test_part();
        let p1 = d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 1, sub: 2 }.pack(), at: DVec3::new(-15.0, 20.0, 10.0) }, inset: 2.0, depth: -2.0, keep: false, draft: 0.0 });
        let p2 = d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 1, sub: 2 }.pack(), at: DVec3::new(15.0, 20.0, 10.0) }, inset: 2.0, depth: 1.5, keep: false, draft: 0.0 });
        h.reset(d, "Insets");
        h.settle();
        eprintln!("  errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-inset-1-near-holes");
        h.st.selection = vec![p2];
        h.st.set_push(30.0, 1.5, true);
        h.st.end_live();
        h.settle();
        h.settle();
        eprintln!("  too wide: inset now {:?} (p1 {p1}) errors {:?}", h.st.doc.feature(p2).and_then(|f| f.push.as_ref()).map(|p| p.inset), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-inset-2-too-wide");
    }

    if want("help") {
        // the help box at the bottom right (Plasticity style), by context
        h.reset(test_part(), "Test part");
        h.shot("zero-help-1-object");
        h.key(egui::Key::F10);
        let e = h.screen_of(Vec3::new(-12.0, 20.0, 15.0));
        h.click(e);
        h.settle();
        h.shot("zero-help-2-edge");
        h.key(egui::Key::Escape);
        h.key(egui::Key::Escape);
        h.key(egui::Key::F8);
        h.key(egui::Key::L);
        h.steps(2);
        h.shot("zero-help-3-sketch");
        h.key(egui::Key::Escape);
        h.st.settings.help = false;
        h.steps(2);
        h.shot("zero-help-4-folded");
        h.st.settings.help = true;
    }

    if want("outliner") {
        // the outliner by kind, and the clicked element's operations in a
        // second column
        let mut d = test_part();
        d.add_round(2.0, false, vec![EdgeRef { faces: [FaceTag { feature: 1, sub: 2 }.pack(), FaceTag { feature: 1, sub: 4 }.pack()], at: DVec3::new(12.0, 20.0, 15.0) }]);
        d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 1, sub: 4 }.pack(), at: DVec3::new(-12.0, 8.0, 15.0) }, inset: 2.0, depth: -1.0, keep: false, draft: 0.0 });
        d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 3, sub: 1 }.pack(), at: DVec3::new(10.0, 30.0, 0.0) }, inset: 2.0, depth: 2.0, keep: false, draft: 0.0 });
        h.reset(d, "Test part");
        h.st.select(Some(1), false);
        h.settle();
        h.shot("zero-outliner-1-block");
        h.st.select(Some(7), false);
        h.steps(3);
        h.shot("zero-outliner-2-boss-step");
        for f in &h.st.doc.features {
            eprintln!("  {} {:?} owner {:?}", f.name, f.id, h.st.owner_of(f.id));
        }
    }

    if want("ipad") {
        ipad(&mut h);
    }

    if want("ipad-studio") {
        ipad_studio(&mut h);
    }

    if want("studio-ops") {
        studio_ops(&mut h);
    }

    if want("studio-lamp") {
        studio_lamp(&mut h);
    }

    if want("sdf-quality") {
        sdf_quality(&mut h);
    }

    if want("ipad-first") {
        ipad_first(&mut h);
    }

    if want("groups") {
        // Romain (21 nov., 12 h 37): groups, "le meilleur de Maya et de 3ds
        // Max": three objects grouped (closed: a click takes them all), the
        // group's own transform (moved, turned, scaled), opened to move one
        // shape alone, closed again, copied, ungrouped, deleted
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut d = Doc::default();
        let block = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let hole = d.add(Op::Carve, Prim::Cylinder { radius: 6.0, height: 30.0 }, DVec3::new(-8.0, -5.0, 0.0), DQuat::IDENTITY);
        let post = d.add(Op::Add, Prim::Cylinder { radius: 9.0, height: 32.0 }, DVec3::new(42.0, 0.0, -4.0), DQuat::IDENTITY);
        let small = d.add(Op::Add, Prim::Box { x: 14.0, y: 14.0, z: 14.0 }, DVec3::new(30.0, 0.0, 34.0), DQuat::IDENTITY);
        let far = d.add(Op::Add, Prim::Box { x: 18.0, y: 10.0, z: 18.0 }, DVec3::new(-50.0, 0.0, 30.0), DQuat::IDENTITY);
        let fillet = d.add_round(4.0, false, vec![EdgeRef { faces: [tag(block, 0), tag(block, 2)], at: DVec3::new(20.0, 20.0, 0.0) }]);
        h.reset(d, "Groups");
        h.st.camera.frame(Vec3::new(-70.0, 0.0, -40.0), Vec3::new(120.0, 45.0, 60.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::F8);
        let say = |h: &Harness, what: &str| {
            let e = |q: DQuat| {
                let (x, y, z) = q.to_euler(glam::EulerRot::XYZ);
                format!("{:.1} {:.1} {:.1}", x.to_degrees(), y.to_degrees(), z.to_degrees())
            };
            eprintln!("  {what}: {} group(s), selection {:?}, selected group {:?}, errors {}, version {}", h.st.doc.groups.len(), h.st.selection, h.st.selected_group().map(|g| g.name.clone()), h.st.model.as_ref().map(|m| m.errors.len()).unwrap_or(99), h.st.version);
            for g in &h.st.doc.groups {
                eprintln!("    {} {:?} at ({:.2} {:.2} {:.2}) rot ({}) scale ({:.2} {:.2} {:.2}) {}", g.name, g.members, g.origin.x, g.origin.y, g.origin.z, e(g.rot), g.scale.x, g.scale.y, g.scale.z, if g.open { "open" } else { "closed" });
            }
            if let Some(t) = h.st.toast.as_ref() {
                eprintln!("    toast: {}", t.text);
            }
        };
        let at = |h: &Harness, id: u32| h.st.doc.feature(id).map(|f| format!("({:.2} {:.2} {:.2})", f.origin.x, f.origin.y, f.origin.z)).unwrap_or_default();
        let on = |h: &Harness, id: u32| {
            let f = h.st.doc.feature(id).unwrap();
            h.screen_of((f.origin + f.axis() * f.prim.height()).as_vec3())
        };
        // the block, then the hole's, the post and the small cube added
        h.click(on(&h, block));
        h.hold(Modifiers::SHIFT);
        h.click(on(&h, post));
        h.click(on(&h, small));
        h.hold(Modifiers::NONE);
        h.st.selection.push(hole);
        h.settle();
        h.shot("zero-groups-1-picked");
        // Ctrl + G
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::G);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "grouped");
        let gid = h.st.doc.groups[0].id;
        h.shot("zero-groups-2-grouped");
        // deselected; the pointer on the post lights the whole group
        h.key(egui::Key::Escape);
        h.steps(2);
        let p = on(&h, post);
        h.move_to(p);
        h.steps(3);
        eprintln!("  hover {:?} with {:?}", h.st.hover_feature, h.st.hover_also);
        h.shot("zero-groups-3-hover");
        // a click on one of its shapes takes the group
        h.click(p);
        h.settle();
        say(&h, "clicked the post");
        // moved by its arrow: every shape, the hole and the fillet with it
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::X) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let to = h.screen_of(c + Vec3::X * 30.0) - s0;
        h.drag(grab, grab + to, 10, false);
        h.steps(3);
        h.shot("zero-groups-4-moving");
        h.press(grab + to, false);
        h.settle();
        say(&h, "moved 30 along X");
        eprintln!("    block {} hole {} post {} small {} far {} fillet at {:?}", at(&h, block), at(&h, hole), at(&h, post), at(&h, small), at(&h, far), h.st.doc.feature(fillet).and_then(|f| f.round.as_ref()).map(|r| r.edges[0].at));
        h.shot("zero-groups-5-moved");
        // E: turned round its pivot
        h.key(egui::Key::E);
        h.settle();
        let pivot = h.st.pivot().unwrap().as_vec3();
        let v = h.st.view();
        let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0 * 0.9;
        let eye = v.eye - pivot;
        let ring = |t: f32| pivot + (Vec3::Z * t.cos() + Vec3::X * t.sin()) * k;
        let t0 = [45f32, 135.0, 225.0, 315.0].into_iter().map(f32::to_radians).max_by(|a, b| (ring(*a) - pivot).dot(eye).total_cmp(&(ring(*b) - pivot).dot(eye))).unwrap();
        let (a, b) = (h.screen_of(ring(t0)), h.screen_of(ring(t0 + 33f32.to_radians())));
        h.move_to(a);
        h.steps(2);
        h.drag(a, b, 12, true);
        h.settle();
        say(&h, "turned");
        eprintln!("    block {} post {} small {}", at(&h, block), at(&h, post), at(&h, small));
        h.shot("zero-groups-6-turned");
        // D + click: its pivot on the block's corner (kept in the document),
        // then back at the middle from the panel's "Centre pivot"
        h.key(egui::Key::W);
        h.settle();
        let corner = h.st.doc.feature(block).unwrap().corners()[1].as_vec3();
        h.key_hold(egui::Key::D, true);
        h.move_to(h.screen_of(corner) + vec2(3.0, -2.0));
        h.steps(2);
        h.click(h.screen_of(corner) + vec2(3.0, -2.0));
        h.key_hold(egui::Key::D, false);
        h.steps(2);
        say(&h, "its pivot put with D on the block's corner");
        eprintln!("    corner {corner:?} pivot {:?}", h.st.pivot());
        h.shot("zero-groups-6b-pivot");
        h.st.put_group_pivot(gid, None);
        h.steps(2);
        say(&h, "pivot centred again");
        // its transform properties: scale 1.25 from the panel
        let g = h.st.doc.group(gid).unwrap().clone();
        h.st.set_group_transform(gid, g.origin, g.rot, DVec3::splat(1.25), "Scale group", true);
        h.st.end_live();
        h.key(egui::Key::W);
        h.settle();
        say(&h, "scaled 1.25 from its properties");
        eprintln!("    block {:?} post {:?}", h.st.doc.feature(block).map(|f| f.prim), h.st.doc.feature(post).map(|f| f.prim));
        h.shot("zero-groups-7-scaled");
        // its bar: Closed, a click opens it
        let toggle = |h: &Harness| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new("group-bar-toggle"))).expect("the group's bar");
        let t = toggle(&h);
        h.move_to(t);
        h.steps(2);
        h.click(t);
        h.settle();
        say(&h, "opened from its bar");
        h.shot("zero-groups-8-open");
        // open: the small cube alone, moved up 12; the group's bar stays
        h.click(on(&h, small));
        h.settle();
        say(&h, "the small cube picked alone");
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Y) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let to = h.screen_of(c + Vec3::Y * 12.0) - s0;
        h.drag(grab, grab + to, 10, true);
        h.settle();
        say(&h, "the small cube moved up");
        eprintln!("    small {} block {}", at(&h, small), at(&h, block));
        h.shot("zero-groups-9-member-moved");
        // closed again from the bar: the group is one thing again, selected
        let t = toggle(&h);
        h.move_to(t);
        h.steps(2);
        h.click(t);
        h.settle();
        say(&h, "closed again");
        h.shot("zero-groups-10-closed");
        // a rectangle over the far cube and one shape of the group: the whole group comes
        h.key(egui::Key::Escape);
        h.steps(2);
        let (a, b) = (on(&h, far), on(&h, small));
        let lo = pos2(a.x.min(b.x) - 30.0, a.y.min(b.y) - 40.0);
        let hi = pos2(a.x.max(b.x) + 12.0, a.y.max(b.y) + 30.0);
        h.drag(lo, hi, 8, false);
        h.steps(2);
        h.shot("zero-groups-11-rectangle");
        h.press(hi, false);
        h.settle();
        say(&h, "rectangle over the far cube and the small one");
        // Ctrl + D on the group: a copy, a group too, moved aside
        h.key(egui::Key::Escape);
        h.steps(2);
        h.click(on(&h, post));
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "duplicated");
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c - Vec3::Z) - s0).normalized();
        let to = h.screen_of(c - Vec3::Z * 110.0) - s0;
        // the arrow points along +Z: grabbed there, pulled back
        let grab = s0 - dir * 55.0;
        h.move_to(grab);
        h.steps(2);
        h.drag(grab, grab + to, 10, true);
        h.settle();
        say(&h, "the copy moved along -Z");
        h.st.frame_all();
        h.steps(30);
        h.settle();
        h.shot("zero-groups-12-copy");
        // Ctrl + Shift + G: the copy ungrouped, its shapes stay
        let before = h.st.version;
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.key(egui::Key::G);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "the copy ungrouped");
        h.shot("zero-groups-13-ungrouped");
        // undone: the group is back, the part not built again
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "ungroup undone");
        eprintln!("    builds asked meanwhile: {}", h.st.version - before);
        // the first group selected by its row in the outliner, deleted, undone
        let row = h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("group-row", gid)))).expect("the group's row");
        h.click(row);
        h.settle();
        say(&h, "its row clicked");
        h.shot("zero-groups-14-row");
        h.key(egui::Key::Delete);
        h.settle();
        say(&h, "deleted");
        eprintln!("    features left {}", h.st.doc.features.len());
        h.shot("zero-groups-15-deleted");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "delete undone");
        eprintln!("    features {}", h.st.doc.features.len());
    }

    if want("freeze") {
        // Delete History (Alt + Shift + D) on an element (FORME_DOC: a saved
        // scene, FORME_FREEZE: its id; else the test part's Block with a
        // fillet and an inset): frozen into one solid, moved, undone
        let (d, id) = match std::env::var("FORME_DOC") {
            Ok(path) => (nurbs_kernel::Doc::from_json(&std::fs::read_to_string(&path).expect("FORME_DOC")).expect("a document"), std::env::var("FORME_FREEZE").ok().and_then(|v| v.parse().ok()).unwrap_or(1)),
            Err(_) => {
                let mut d = test_part();
                d.add_round(2.0, false, vec![EdgeRef { faces: [FaceTag { feature: 1, sub: 2 }.pack(), FaceTag { feature: 1, sub: 4 }.pack()], at: DVec3::new(12.0, 20.0, 15.0) }]);
                d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 1, sub: 4 }.pack(), at: DVec3::new(-12.0, 8.0, 15.0) }, inset: 2.0, depth: -1.0, keep: false, draft: 0.0 });
                (d, 1)
            }
        };
        h.reset(d, "Freeze");
        h.settle();
        let errors = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.len()).unwrap_or(0);
        let faces = |h: &Harness| h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0);
        h.key(egui::Key::Escape);
        h.key(egui::Key::Num1);
        h.st.selection = vec![id];
        h.st.frame_selection();
        h.settle();
        h.move_to(pos2(1500.0, 120.0));
        h.steps(3);
        h.shot("zero-freeze-1-before");
        eprintln!("  before: {} features, {} operations of it, {} faces, {} errors", h.st.doc.features.len(), h.st.element_ops(id).len(), faces(&h), errors(&h));
        h.hold(Modifiers { alt: true, shift: true, ..Default::default() });
        h.key(egui::Key::D);
        h.hold(Modifiers::default());
        for _ in 0..4 {
            h.settle();
        }
        h.steps(3);
        h.shot("zero-freeze-2-frozen");
        let fz = h.st.doc.feature(id).map(|f| f.frozen.is_some()).unwrap_or(false);
        eprintln!("  frozen {fz}: {} features, {} operations of it, {} faces, {} errors, toast {:?}", h.st.doc.features.len(), h.st.element_ops(id).len(), faces(&h), errors(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        let mut log = vec![];
        let before = h.st.doc.clone();
        gizmo_drag(&mut h, &mut log, "frozen element", &[id], Vec3::X, "zero-freeze-3-moved");
        let _ = before;
        h.st.undo_doc();
        h.settle();
        h.settle();
        eprintln!("  undone: {} features, {} operations of it, {} faces, {} errors, frozen {}", h.st.doc.features.len(), h.st.element_ops(id).len(), faces(&h), errors(&h), h.st.doc.feature(id).map(|f| f.frozen.is_some()).unwrap_or(false));
        h.shot("zero-freeze-4-undone");
    }

    if want("uni-doc") {
        // FORME_DOC a saved scene, FORME_PAINT a shape: its whole Object
        // picked, Y then R: the box round the part as built
        if let Ok(path) = std::env::var("FORME_DOC") {
            let d = nurbs_kernel::Doc::from_json(&std::fs::read_to_string(&path).expect("FORME_DOC")).expect("a document");
            let id: u32 = std::env::var("FORME_PAINT").ok().and_then(|v| v.parse().ok()).unwrap_or(1);
            h.reset(d, "Scene");
            h.settle();
            h.key(egui::Key::Escape);
            let ids = h.st.doc.objects.iter().find(|o| o.members.contains(&id)).map(|o| o.members.clone()).unwrap_or(vec![id]);
            h.st.selection = ids;
            h.st.frame_selection();
            h.settle();
            h.key(egui::Key::Y);
            h.steps(3);
            eprintln!("  cage {:?}", h.st.cage().map(|c| (c.lo, c.hi)));
            h.shot("zero-uni-doc-1-y");
            h.key(egui::Key::R);
            h.steps(3);
            h.shot("zero-uni-doc-2-r");
        }
    }

    if want("sel-doc") {
        // FORME_DOC a saved scene, FORME_SEL a step selected (FORME_MODE 1
        // to 4): its handles printed and shot
        if let Ok(path) = std::env::var("FORME_DOC") {
            let d = nurbs_kernel::Doc::from_json(&std::fs::read_to_string(&path).expect("FORME_DOC")).expect("a document");
            let id: u32 = std::env::var("FORME_SEL").ok().and_then(|v| v.parse().ok()).unwrap_or(1);
            h.reset(d, "Scene");
            h.settle();
            let key = match std::env::var("FORME_MODE").as_deref() {
                Ok("1") => egui::Key::Num2,
                Ok("2") => egui::Key::Num3,
                Ok("3") => egui::Key::Num4,
                _ => egui::Key::Num1,
            };
            h.key(key);
            h.st.selection = vec![id];
            h.st.frame_selection();
            h.settle();
            h.steps(3);
            let ph = h.st.push_handles();
            eprintln!("  push handles {:?}", ph.map(|p| (p.base, p.tip, p.n)));
            if let Some(m) = h.st.model.as_ref() {
                for (i, f) in m.faces.iter().enumerate().filter(|(_, f)| f.tag.map(|t| t.feature == id).unwrap_or(false)) {
                    eprintln!("  face {i} {:?} point {:?} n {:?}", f.tag, f.point, f.normal);
                }
            }
            eprintln!("  pivot {:?}", h.st.pivot());
            h.shot("zero-sel-doc");
        }
    }

    if want("paint") {
        // An element's material on all its faces (Romain 23 nov., 21 h 03:
        // the pocket's walls and the Shell's stayed grey): FORME_DOC a saved
        // scene, FORME_PAINT the element; each feature whose faces lie in the
        // element's box, with the material they show
        let (d, id) = match std::env::var("FORME_DOC") {
            Ok(path) => (nurbs_kernel::Doc::from_json(&std::fs::read_to_string(&path).expect("FORME_DOC")).expect("a document"), std::env::var("FORME_PAINT").ok().and_then(|v| v.parse().ok()).unwrap_or(1)),
            Err(_) => {
                let mut d = test_part();
                d.features[0].material = 2;
                (d, 1)
            }
        };
        h.reset(d, "Paint");
        h.settle();
        h.settle();
        h.key(egui::Key::Escape);
        h.st.selection = vec![id];
        h.st.frame_selection();
        h.settle();
        let want_m = h.st.doc.feature(id).map(|f| f.material).unwrap_or(0);
        if let Some(m) = h.st.model.clone() {
            // the element's own faces' box
            let (mut lo, mut hi) = (Vec3::splat(f32::MAX), Vec3::splat(f32::MIN));
            for (t, tri) in m.triangles.iter().enumerate() {
                let f = m.tri_face[t] as usize;
                if m.faces[f].tag.map(|x| h.st.paint_owner(h.st.element_of(x.feature)) == id).unwrap_or(false) {
                    for &v in tri {
                        let p = Vec3::from(m.positions[v as usize]);
                        lo = lo.min(p);
                        hi = hi.max(p);
                    }
                }
            }
            let mut rows: std::collections::BTreeMap<(u32, u32, u32), usize> = Default::default();
            for (t, tri) in m.triangles.iter().enumerate() {
                let f = m.tri_face[t] as usize;
                let Some(tag) = m.faces[f].tag else { continue };
                let c = tri.iter().map(|&v| Vec3::from(m.positions[v as usize])).sum::<Vec3>() / 3.0;
                if c.cmpge(lo - 0.05).all() && c.cmple(hi + 0.05).all() {
                    *rows.entry((tag.feature, h.st.paint_owner(h.st.element_of(tag.feature)), h.st.face_material(f))).or_default() += 1;
                }
            }
            eprintln!("  element {id} material {want_m}, its box {lo:?} {hi:?}");
            for ((fid, el, mat), n) in rows {
                let name = h.st.doc.feature(fid).map(|f| f.name.clone()).unwrap_or_default();
                eprintln!("  {}{fid} {name}: element {el}, material {mat}, {n} triangles", if mat != want_m { "!! " } else { "   " });
            }
        }
        h.move_to(pos2(1500.0, 120.0));
        h.steps(3);
        h.shot("zero-paint-1");
    }

    if want("delete-edges") {
        // Delete edges between flat faces nearly on one plane (23 nov.,
        // 19 h 25, his leg's end in three bands 0.19 mm apart; FORME_DOC: a
        // saved scene, FORME_EDGES: "tag,tag,x,y,z;…"; else a block's front
        // cut by the Knife, its right edge moved 0.3 mm out): one flat face
        let (d, edges) = match std::env::var("FORME_DOC") {
            Ok(path) => {
                let d = nurbs_kernel::Doc::from_json(&std::fs::read_to_string(&path).expect("FORME_DOC")).expect("a document");
                let edges: Vec<EdgeRef> = std::env::var("FORME_EDGES")
                    .expect("FORME_EDGES")
                    .split(';')
                    .map(|e| {
                        let v: Vec<f64> = e.split(',').map(|x| x.trim().parse().unwrap()).collect();
                        EdgeRef { faces: [v[0] as i64, v[1] as i64], at: DVec3::new(v[2], v[3], v[4]) }
                    })
                    .collect();
                (d, edges)
            }
            Err(_) => {
                let mut d = nurbs_kernel::Doc::default();
                let b = d.add(nurbs_kernel::Op::Add, nurbs_kernel::Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, glam::DQuat::IDENTITY);
                let t = |s: u16| FaceTag { feature: b, sub: s }.pack();
                let kp = |faces: [i64; 2], at: DVec3| nurbs_kernel::doc::KnifePoint { edge: EdgeRef { faces, at }, f: 0.5, at };
                d.add_knife(nurbs_kernel::doc::Knife { pts: vec![kp([t(4), t(2)], DVec3::new(0.0, 20.0, 15.0)), kp([t(4), t(3)], DVec3::new(0.0, 0.0, 15.0))], segs: vec![[0, 1]], remove_faces: vec![], remove_edges: vec![], fill: vec![] }, "Knife");
                d.add_tweak(nurbs_kernel::doc::Tweak { comp: nurbs_kernel::doc::Comp::Edge(EdgeRef { faces: [t(4), t(0)], at: DVec3::new(20.0, 10.0, 15.0) }), delta: DVec3::new(0.0, 0.0, 0.3), more: vec![], scale: DVec3::ONE, copy: false, about: None, sweep: true, bend: true });
                (d, vec![EdgeRef { faces: [t(4), t(4)], at: DVec3::new(0.0, 10.0, 15.0) }])
            }
        };
        h.reset(d, "Delete edges");
        h.settle();
        let tags: Vec<i64> = edges.iter().flat_map(|e| e.faces).collect();
        let count = |h: &Harness| h.st.model.as_ref().map(|m| m.faces.iter().filter(|f| f.tag.map(|t| tags.contains(&t.pack())).unwrap_or(false)).count()).unwrap_or(0);
        h.key(egui::Key::Escape);
        h.key(egui::Key::Num3);
        h.st.edge_sel = edges.clone();
        h.st.frame_current();
        h.settle();
        h.move_to(pos2(1500.0, 120.0));
        h.steps(3);
        h.shot("zero-delete-edges-1-before");
        eprintln!("  before: {} faces of those tags", count(&h));
        h.key(egui::Key::Delete);
        for _ in 0..3 {
            h.settle();
        }
        h.steps(3);
        h.shot("zero-delete-edges-2-after");
        eprintln!("  after: {} faces of those tags, errors {:?}, toast {:?}", count(&h), h.st.model.as_ref().map(|m| m.errors.iter().filter(|e| e.starts_with("Delete edges")).cloned().collect::<Vec<_>>()), h.st.toast.as_ref().map(|t| t.text.clone()));
    }

    if want("orphans") {
        // operations left by a shape deleted in a document from before
        // 20 nov. (FORME_DOC: a saved scene): the outliner's row takes them
        // away, one undo step
        let d = match std::env::var("FORME_DOC") {
            Ok(path) => nurbs_kernel::Doc::from_json(&std::fs::read_to_string(&path).expect("FORME_DOC")).expect("a document"),
            Err(_) => {
                let mut d = test_part();
                d.add_round(2.0, false, vec![EdgeRef { faces: [FaceTag { feature: 1, sub: 2 }.pack(), FaceTag { feature: 1, sub: 4 }.pack()], at: DVec3::new(12.0, 20.0, 15.0) }]);
                d.add_round(1.0, false, vec![EdgeRef { faces: [FaceTag { feature: 3, sub: 0 }.pack(), FaceTag { feature: 3, sub: 1 }.pack()], at: DVec3::new(17.0, 30.0, 0.0) }]);
                d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 3, sub: 1 }.pack(), at: DVec3::new(10.0, 30.0, 0.0) }, inset: 2.0, depth: 2.0, keep: false, draft: 0.0 });
                // the boss gone, as an old Delete left it
                d.features.retain(|f| f.id != 3);
                d
            }
        };
        h.reset(d, "Leftovers");
        h.settle();
        let errors = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.len()).unwrap_or(0);
        let row = h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new("orphans-row"))).expect("the leftover row");
        h.move_to(row);
        h.steps(3);
        h.shot("zero-orphans-1-row");
        eprintln!("  {} features, {} leftover, {} errors", h.st.doc.features.len(), h.st.doc.orphans().len(), errors(&h));
        h.click(row);
        h.settle();
        h.move_to(pos2(800.0, 300.0));
        h.steps(3);
        h.shot("zero-orphans-2-removed");
        eprintln!("  {} features, {} leftover, {} errors, toast {:?}", h.st.doc.features.len(), h.st.doc.orphans().len(), errors(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.st.undo();
        h.settle();
        eprintln!("  undone: {} features, {} leftover, {} errors", h.st.doc.features.len(), h.st.doc.orphans().len(), errors(&h));
    }

    if want("history") {
        // the history strip: the Block's own history (its fillet and
        // inset), back to the fillet, scrubbed, the fillet turned off in
        // the pop-up; the fixed Sub Outliner; the scene's undo history
        let mut d = test_part();
        d.add_round(2.0, false, vec![EdgeRef { faces: [FaceTag { feature: 1, sub: 2 }.pack(), FaceTag { feature: 1, sub: 4 }.pack()], at: DVec3::new(12.0, 20.0, 15.0) }]);
        d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 1, sub: 4 }.pack(), at: DVec3::new(-12.0, 8.0, 15.0) }, inset: 2.0, depth: -1.0, keep: false, draft: 0.0 });
        d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 3, sub: 1 }.pack(), at: DVec3::new(10.0, 30.0, 0.0) }, inset: 2.0, depth: 2.0, keep: false, draft: 0.0 });
        h.reset(d, "Test part");
        let cell = |h: &Harness, i: usize| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("hist-cell", i)))).expect("cell drawn");
        let row = |h: &Harness, id: u64| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("row", id)))).expect("row drawn");
        h.st.select(Some(1), false);
        h.steps(3);
        h.move_to(cell(&h, 1));
        h.steps(3);
        h.shot("zero-history-1-block");
        h.click(cell(&h, 1));
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-history-2-back");
        eprintln!("  marker {} suspended {:?}", h.st.marker_of(1), h.st.doc.features.iter().filter(|f| f.suspended).map(|f| f.name.clone()).collect::<Vec<_>>());
        // held on the last icon and dragged to the first: the shape alone
        let (a, b) = (cell(&h, 2), cell(&h, 0));
        h.drag(a, b, 10, false);
        h.settle();
        h.shot("zero-history-3-scrub");
        eprintln!("  scrubbed to {}", h.st.marker_of(1));
        h.drag(b, a, 6, false);
        h.press(a, false);
        h.settle();
        eprintln!("  released at {} · undo {:?}", h.st.marker_of(1), h.st.undo_labels());
        // the fillet's pop-up and its tick: turned off, the inset still built
        h.move_to(cell(&h, 1));
        h.steps(3);
        let c = cell(&h, 1);
        h.move_to(c + vec2(0.0, -30.0));
        h.steps(2);
        let tick = h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new("history-tick"))).expect("pop-up tick");
        h.move_to(tick);
        h.steps(2);
        h.click(tick);
        h.settle();
        h.move_to(tick);
        h.steps(3);
        h.shot("zero-history-4-off");
        eprintln!("  fillet visible {} errors {:?}", h.st.doc.features[4].visible, h.st.model.as_ref().map(|m| m.errors.clone()));
        // the fixed Sub Outliner, a right click on the inset's row
        h.st.settings.sub_fixed = true;
        h.steps(3);
        let r = row(&h, 6);
        h.rpress(r, true);
        h.rpress(r, false);
        h.steps(3);
        h.shot("zero-history-5-fixed-menu");
        h.key(egui::Key::Escape);
        // a new operation while the marker is back goes in at the marker
        h.st.set_marker(1, 1);
        h.settle();
        h.st.edit("Inset", |d| {
            d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: 1, sub: 0 }.pack(), at: DVec3::new(20.0, 10.0, 0.0) }, inset: 3.0, depth: -1.0, keep: false, draft: 0.0 });
        });
        h.settle();
        eprintln!("  order {:?}", h.st.doc.features.iter().map(|f| format!("{}{}", f.name, if f.suspended { " (out)" } else { "" })).collect::<Vec<_>>());
        h.st.select(Some(1), false);
        h.steps(3);
        h.shot("zero-history-6-inserted");
        // nothing selected: the scene's undo history
        h.st.select(None, false);
        h.st.settings.sub_fixed = false;
        h.steps(3);
        h.move_to(cell(&h, 2));
        h.steps(3);
        h.shot("zero-history-7-scene");
    }

    if want("qwer") {
        // Maya's Q W E R: E rings turn the slot, R cubes scale the boss, the
        // centre scales all, Q hides the gizmo, W brings the arrows back
        h.reset(test_part(), "Test part");
        h.st.select(Some(4), false);
        h.key(egui::Key::E);
        h.settle();
        h.shot("zero-qwer-1-rotate");
        let pivot = h.st.pivot().unwrap().as_vec3();
        let v = h.st.view();
        let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0 * 0.9;
        let eye = v.eye - pivot;
        // the Y ring (in X Z): its front point between two axes
        let ring = |t: f32| pivot + (Vec3::Z * t.cos() + Vec3::X * t.sin()) * k;
        let t0 = [45f32, 135.0, 225.0, 315.0].into_iter().map(f32::to_radians).max_by(|a, b| (ring(*a) - pivot).dot(eye).total_cmp(&(ring(*b) - pivot).dot(eye))).unwrap();
        let (a, b) = (h.screen_of(ring(t0)), h.screen_of(ring(t0 + 33f32.to_radians())));
        h.move_to(a);
        h.steps(2);
        h.drag(a, b, 12, false);
        h.settle();
        h.shot("zero-qwer-2-rotating");
        eprintln!("  rotate readout {:?}", h.st.gizmo_readout);
        h.press(b, false);
        h.settle();
        h.shot("zero-qwer-3-rotated");
        eprintln!("  slot rot {:?}", h.st.doc.features[3].rot);
        // R on the boss: its Y cube pulled up half as much again
        h.st.select(Some(3), false);
        h.key(egui::Key::R);
        h.settle();
        h.shot("zero-qwer-4-scale");
        // the classic gizmo again (21 nov.): the Y cube pulled up half as far
        // again
        let pivot = h.st.pivot().unwrap().as_vec3();
        let v = h.st.view();
        let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
        let (a, b) = (h.screen_of(pivot + Vec3::Y * k), h.screen_of(pivot + Vec3::Y * k * 1.5));
        h.move_to(a);
        h.steps(2);
        eprintln!("  hot {:?}", h.st.hot_handle);
        h.drag(a, b, 12, false);
        h.settle();
        h.shot("zero-qwer-5-scaling");
        eprintln!("  scale readout {:?}", h.st.gizmo_readout);
        h.press(b, false);
        h.settle();
        // the centre: dragged to the right, bigger all round
        let c = h.screen_of(h.st.pivot().unwrap().as_vec3());
        h.move_to(c);
        h.steps(2);
        h.drag(c, c + vec2(40.0, 0.0), 8, false);
        h.settle();
        eprintln!("  scale all readout {:?}", h.st.gizmo_readout);
        h.press(c + vec2(40.0, 0.0), false);
        h.settle();
        h.shot("zero-qwer-6-scaled");
        eprintln!("  boss {:?}", h.st.doc.features[2].prim);
        h.key(egui::Key::Q);
        h.steps(2);
        h.shot("zero-qwer-7-select");
        h.key(egui::Key::W);
        h.steps(2);
        h.shot("zero-qwer-8-move");
        let names: Vec<String> = h.st.undo_labels();
        eprintln!("  undo steps: {names:?}");
    }

    if want("fields") {
        // value fields: a middle-button drag across changes the value, a
        // click types one (3 decimals at most); the thin sliders
        h.reset(test_part(), "Test part");
        h.st.select(Some(3), false);
        h.steps(3);
        let f = pos2(270.0, 406.0);
        h.move_to(f);
        h.steps(2);
        h.mpress(f, true);
        for i in 1..=12 {
            h.move_to(f + vec2(5.0 * i as f32, 0.0));
        }
        h.steps(2);
        h.shot("zero-fields-1-middle-drag");
        h.mpress(f + vec2(60.0, 0.0), false);
        h.settle();
        eprintln!("  boss after middle drag {:?}", h.st.doc.features[2].prim);
        h.click(f);
        h.steps(2);
        for _ in 0..8 {
            h.key(egui::Key::Backspace);
        }
        h.type_text("8,12345");
        h.steps(1);
        h.shot("zero-fields-2-typing");
        h.key(egui::Key::Enter);
        h.settle();
        h.shot("zero-fields-3-typed");
        eprintln!("  boss after typing {:?}", h.st.doc.features[2].prim);
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("materials") {
        // the materials island under the rail: a ball dragged onto a shape,
        // in Face mode onto a face, then a click on picked faces
        h.reset(test_part(), "Test part");
        h.st.select(Some(3), false);
        h.steps(3);
        let ball = |h: &Harness, i: usize| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("mat-ball", i)))).expect("ball drawn");
        let front = h.screen_of(Vec3::new(-12.0, 8.0, 15.0));
        h.move_to(ball(&h, 2));
        h.steps(3);
        h.shot("zero-materials-1-island");
        // Orange onto the Block
        h.drag(ball(&h, 2), front, 14, false);
        h.steps(3);
        h.shot("zero-materials-2-drag");
        h.press(front, false);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-materials-3-dropped");
        eprintln!("  block material {} paint {:?}", h.st.doc.features[0].material, h.st.doc.paint);
        // Face mode: Steel onto the top face
        h.st.set_sel_mode(SelMode::Face);
        h.steps(2);
        let top = h.screen_of(Vec3::new(-14.0, 20.0, 10.0));
        h.drag(ball(&h, 4), top, 14, false);
        h.steps(3);
        h.shot("zero-materials-4-face-drag");
        h.press(top, false);
        h.settle();
        // two faces picked (the boss's side and the front), Green clicked
        let side = h.screen_of(Vec3::new(10.0 + 7.0 * 0.6, 25.0, 7.0 * 0.8));
        h.click(side);
        h.hold(Modifiers::SHIFT);
        h.click(front);
        h.hold(Modifiers::NONE);
        h.click(ball(&h, 1));
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-materials-5-faces");
        eprintln!("  paint {:?}", h.st.doc.paint);
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("materials-own") {
        // a document's own balls (18 Dec.): "+" copies the current ball, the
        // copy given to the picked shape and dragged onto another, a second
        // one, the last taken away by its right-click menu, undo
        h.reset(test_part(), "Test part");
        h.st.select(Some(3), false);
        h.steps(3);
        let ball = |h: &Harness, i: usize| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("mat-ball", i)))).expect("ball drawn");
        let add = |h: &Harness| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new("mat-add"))).expect("+ drawn");
        let count = |h: &Harness| nurbs_app::materials::count(&h.st.doc);
        h.click(ball(&h, 2));
        h.settle();
        h.move_to(add(&h));
        h.steps(3);
        h.shot("zero-materials-own-1-plus");
        h.click(add(&h));
        h.settle();
        eprintln!("  after +: {} balls, new shapes' material {}, looks {:?}", count(&h), h.st.material, h.st.doc.looks);
        // its colour set as the slots under the balls do
        h.st.edit_look(6, "Material colour", |l| l.color = [0.07, 0.80, 0.82]);
        h.st.end_look();
        h.click(ball(&h, 6));
        h.settle();
        let front = h.screen_of(Vec3::new(-12.0, 8.0, 15.0));
        h.drag(ball(&h, 6), front, 14, false);
        h.steps(2);
        h.press(front, false);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-materials-own-2-given");
        eprintln!("  materials of the features {:?}", h.st.doc.features.iter().map(|f| f.material).collect::<Vec<_>>());
        h.click(add(&h));
        h.settle();
        h.click(add(&h));
        h.settle();
        eprintln!("  after two more: {} balls", count(&h));
        h.move_to(ball(&h, 8));
        h.steps(3);
        h.shot("zero-materials-own-3-rows");
        // the last one goes by its menu
        let last = ball(&h, 8);
        h.rpress(last, true);
        h.rpress(last, false);
        h.steps(4);
        h.shot("zero-materials-own-4-menu");
        let remove = h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new("mat-remove"))).expect("menu shown");
        h.click(remove);
        h.settle();
        eprintln!("  after Remove: {} balls, toast {:?}", count(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-materials-own-5-removed");
        h.st.undo();
        h.settle();
        eprintln!("  after undo: {} balls", count(&h));
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
        // saved and read again
        let json = serde_json::to_string(&h.st.doc).unwrap();
        let back: nurbs_kernel::Doc = serde_json::from_str(&json).unwrap();
        eprintln!("  read again: {} balls, ball 6 {:?}", nurbs_app::materials::count(&back), nurbs_app::materials::look(&back, 6).color);
    }

    if want("looks") {
        // the slots under the balls (Romain 20 nov., 15 h 42): a colour
        // picked, the specular up, a material made see-through
        h.reset(test_part(), "Test part");
        let ball = |h: &Harness, i: usize| h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new(("mat-ball", i)))).expect("ball drawn");
        let slot = |h: &Harness, k: usize| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new(("look-slot", k)))).expect("slot drawn");
        h.st.select(Some(1), false);
        h.steps(3);
        h.click(ball(&h, 2));
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-looks-1-slots");
        // the colour row opens the picker; a teal in the square, the hue bar
        h.click(slot(&h, 0).center());
        h.steps(3);
        let hb = slot(&h, 4);
        h.drag(hb.center(), pos2(hb.min.x + hb.width() * 0.53, hb.center().y), 6, true);
        h.steps(2);
        let sq = slot(&h, 3);
        h.drag(sq.center(), pos2(sq.min.x + sq.width() * 0.62, sq.min.y + sq.height() * 0.3), 6, true);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-looks-2-color");
        eprintln!("  looks {:?}", h.st.doc.looks);
        // the picker closed, the specular to 100 %
        h.click(slot(&h, 0).center());
        h.steps(3);
        let sp = slot(&h, 1);
        h.drag(sp.center(), pos2(sp.max.x - 1.0, sp.center().y), 6, true);
        h.settle();
        // nothing selected, Orange for the new shapes: its slots stay shown
        h.st.select(None, false);
        h.steps(2);
        h.click(ball(&h, 2));
        h.move_to(pos2(800.0, 120.0));
        h.steps(2);
        h.shot("zero-looks-3-specular");
        // the boss in Steel, Steel at 65 % transparency
        h.st.select(Some(3), false);
        h.steps(3);
        h.click(ball(&h, 4));
        h.settle();
        let tr = slot(&h, 2);
        h.drag(tr.min + vec2(4.0, tr.height() / 2.0), pos2(tr.min.x + 2.0 + (tr.width() - 4.0) * 0.65, tr.center().y), 8, true);
        h.settle();
        h.st.select(None, false);
        h.steps(2);
        h.click(ball(&h, 4));
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-looks-4-transparent");
        eprintln!("  looks {:?}", h.st.doc.looks);
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
        // one undo of the document: the transparency back
        h.st.undo_doc();
        h.settle();
        eprintln!("  after undo {:?}", h.st.doc.looks);
    }

    if want("mirror") {
        // Mirror (Alt + M): half a part (a block from x = −5 to 35, a hole,
        // a boss), mirrored across X; then a fillet picked on the mirror
        // side, the boss moved, a slot carved on the far side: all made on
        // both sides; the window set to Z
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::new(15.0, 0.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(b).unwrap().name = "Block".into();
        let hole = d.add(Op::Carve, Prim::Cylinder { radius: 4.0, height: 30.0 }, DVec3::new(24.0, -5.0, -6.0), DQuat::IDENTITY);
        d.feature_mut(hole).unwrap().name = "Hole".into();
        let boss = d.add(Op::Add, Prim::Cylinder { radius: 5.0, height: 8.0 }, DVec3::new(14.0, 20.0, 5.0), DQuat::IDENTITY);
        d.feature_mut(boss).unwrap().name = "Boss".into();
        h.reset(d, "Mirror");
        h.st.camera.dist *= 1.35;
        h.st.camera.yaw -= 0.35;
        h.st.camera.pitch += 0.12;
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-mirror-1-half");
        h.hold(Modifiers::ALT);
        h.key(egui::Key::M);
        h.hold(Modifiers::NONE);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-mirror-2-mirrored");
        eprintln!("  mirror: {:?}", h.st.selected_mirror().map(|f| (f.name.clone(), f.mirror)));
        // the far end's top front edge picked (the mirror side), filleted
        h.st.select(None, false);
        h.key(egui::Key::Num3);
        let e = h.screen_of(Vec3::new(-35.0, 20.0, 0.0));
        h.click(e);
        h.st.set_round(4.0, false, true);
        h.st.end_live();
        h.settle();
        h.key(egui::Key::Q);
        h.st.select(None, false);
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-mirror-3-fillet");
        // the boss moved (its own side): both move
        h.st.edit("Move", |d| d.feature_mut(boss).unwrap().origin.z = -4.0);
        // a slot carved on the far side, after the Mirror
        h.st.edit("Slot", |d| {
            let s = d.add(Op::Carve, Prim::Box { x: 6.0, y: 6.0, z: 40.0 }, DVec3::new(-26.0, 15.0, 0.0), DQuat::IDENTITY);
            d.feature_mut(s).unwrap().name = "Slot".into();
        });
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-mirror-4-live");
        // the Mirror selected again: across Z, keeping −Z
        let mid = h.st.doc.features.iter().find(|f| f.mirror.is_some()).map(|f| f.id).unwrap();
        h.st.selection = vec![mid];
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-mirror-5-selected");
        h.st.set_mirror(nurbs_kernel::Mirror { axis: 2, offset: 0.0, flip: true, single: false }, true);
        h.st.end_live();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-mirror-6-z");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("array") {
        // Pattern / Array (Ctrl + Shift + D): a vent carved in a plate, its
        // rim rounded, picked and repeated: 4 in a line as it comes, 8 a
        // step of 10, a grid of 2 rows; the original made wider (the copies
        // follow), an inset sunk in a copy's floor (made in every one);
        // then a boss with its hole, 8 round a disc, then 5 over 180°
        let mut d = Doc::default();
        let plate = d.add(Op::Add, Prim::Box { x: 90.0, y: 8.0, z: 60.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(plate).unwrap().name = "Plate".into();
        let vent = d.add(Op::Carve, Prim::Profile { x: 5.0, y: 10.0, z: 16.0 }, DVec3::new(-36.0, 5.0, -12.0), DQuat::IDENTITY);
        d.feature_mut(vent).unwrap().name = "Vent".into();
        d.feature_mut(vent).unwrap().profile = Some(nurbs_kernel::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], smooth: vec![false; 4], corner: vec![2.5; 4], tension: vec![], open: false, spline: false });
        h.reset(d, "Array");
        h.st.camera.dist *= 1.2;
        h.st.camera.pitch += 0.25;
        h.settle();
        // the rim rounded (one edge: OpenCascade runs it round)
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(-33.5, 8.0, -12.0)));
        h.st.set_round(0.8, false, true);
        h.st.end_live();
        h.settle();
        h.key(egui::Key::Num1);
        h.st.select(None, false);
        h.click(h.screen_of(Vec3::new(-36.0, 5.0, -12.0)));
        h.settle();
        eprintln!("  picked: {:?}", h.st.selection.iter().filter_map(|id| h.st.doc.feature(*id)).map(|f| f.name.clone()).collect::<Vec<_>>());
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-1-vent");
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-2-four");
        let arr = |h: &Harness| h.st.selected_array().and_then(|f| f.array.clone()).unwrap();
        eprintln!("  array: {:?}", arr(&h));
        let a = arr(&h);
        h.st.set_array(nurbs_kernel::Array { count: 8, step: DVec3::new(10.0, 0.0, 0.0), ..a }, true);
        h.st.end_live();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-3-line");
        let a = arr(&h);
        h.st.set_array(nurbs_kernel::Array { kind: nurbs_kernel::ArrayKind::Grid, count2: 2, step2: DVec3::new(0.0, 0.0, 24.0), ..a }, true);
        h.st.end_live();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-4-grid");
        // the original wider: the copies follow
        h.st.edit("Width", |d| {
            let f = d.feature_mut(vent).unwrap();
            f.prim = Prim::Profile { x: 6.0, y: 10.0, z: 16.0 };
            f.profile.as_mut().unwrap().corner = vec![3.0; 4];
        });
        h.st.select(None, false);
        h.settle();
        // the floor of a copy (the second row's sixth) inset and sunk
        h.key(egui::Key::Num4);
        let floor = h.screen_of(Vec3::new(14.0, 5.0, 12.0));
        h.click(floor);
        h.settle();
        h.move_to(floor);
        h.key(egui::Key::I);
        h.settle();
        h.st.set_push(1.0, -1.5, true);
        h.st.end_live();
        h.settle();
        eprintln!("  order: {:?}", h.st.doc.features.iter().map(|f| f.name.clone()).collect::<Vec<_>>());
        h.key(egui::Key::Num1);
        h.st.select(None, false);
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-5-follow");
        eprintln!("  errors: {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        // round a disc: a boss and its hole, 8 times
        let mut d = Doc::default();
        let disc = d.add(Op::Add, Prim::Cylinder { radius: 40.0, height: 8.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(disc).unwrap().name = "Disc".into();
        let boss = d.add(Op::Add, Prim::Cylinder { radius: 5.0, height: 6.0 }, DVec3::new(30.0, 8.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(boss).unwrap().name = "Boss".into();
        let hole = d.add(Op::Carve, Prim::Cylinder { radius: 2.0, height: 20.0 }, DVec3::new(30.0, -2.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(hole).unwrap().name = "Hole".into();
        h.reset(d, "Array round");
        h.st.camera.dist *= 1.15;
        h.st.camera.pitch += 0.2;
        h.settle();
        // the boss's foot rounded
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(30.0, 8.0, 5.0)));
        h.st.set_round(1.5, false, true);
        h.st.end_live();
        h.settle();
        h.key(egui::Key::Num1);
        h.st.selection = vec![boss, hole];
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        let a = arr(&h);
        h.st.set_array(nurbs_kernel::Array { kind: nurbs_kernel::ArrayKind::Circle, count: 8, ..a }, true);
        h.st.end_live();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-6-circle");
        eprintln!("  circle: {:?}", arr(&h));
        let a = arr(&h);
        h.st.set_array(nurbs_kernel::Array { count: 5, angle: 180.0, ..a }, true);
        h.st.end_live();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-array-7-half");
        eprintln!("  errors: {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("shell") {
        // Shell (Romain 20 nov., 20 h 58: "Continue les shell"): a case with
        // rounded corners and a hole through it; its top face picked in Face
        // mode, Alt + S: hollowed with 2 mm walls, the top open; its dot
        // dragged to 4 mm; outwards; the front opened too (Pick faces); an
        // inner edge rounded after it; then a closed block hollowed (X-ray)
        // and asked too thick (it stops at the thickest that works)
        use nurbs_app::state::Handle;
        let mut d = Doc::default();
        let case = d.add(Op::Add, Prim::Box { x: 80.0, y: 30.0, z: 50.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(case).unwrap().name = "Case".into();
        let tg = |sub: u16| nurbs_kernel::model::FaceTag { feature: case, sub }.pack();
        let corners: Vec<nurbs_kernel::EdgeRef> = [(0u16, 4u16, 40.0, 25.0), (1, 4, -40.0, 25.0), (0, 5, 40.0, -25.0), (1, 5, -40.0, -25.0)].iter().map(|(a, b, x, z)| nurbs_kernel::EdgeRef { faces: [tg(*a), tg(*b)], at: DVec3::new(*x, 15.0, *z) }).collect();
        d.add_round(8.0, false, corners);
        let hole = d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 40.0 }, DVec3::new(24.0, -5.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(hole).unwrap().name = "Hole".into();
        h.reset(d, "Shell");
        h.st.camera.dist *= 1.3;
        h.st.camera.pitch += 0.3;
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-shell-1-part");
        // the top face picked
        h.key(egui::Key::Num4);
        h.click(h.screen_of(Vec3::new(-12.0, 30.0, 6.0)));
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-shell-2-face");
        h.hold(Modifiers::ALT);
        h.key(egui::Key::S);
        h.hold(Modifiers::NONE);
        h.settle();
        let shell = |h: &Harness| h.st.selected_shell().and_then(|f| f.shell.clone());
        eprintln!("  shell: {:?} errors {:?}", shell(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-shell-3-open");
        // its dot hovered, then dragged to 4 mm
        let g = h.st.shell_grip().expect("grip");
        let p = h.screen_of(g.at.as_vec3());
        h.move_to(p);
        h.steps(3);
        eprintln!("  hot: {:?}", h.st.hot_handle == Some(Handle::ShellThick));
        h.shot("zero-shell-4-hover");
        let q = h.screen_of((g.from + g.dir * 4.0).as_vec3());
        h.drag(p, q, 10, false);
        h.settle();
        h.shot("zero-shell-5-four");
        h.press(q, false);
        h.settle();
        eprintln!("  thickness: {:?}", shell(&h).map(|s| s.thickness));
        // outwards
        let s0 = shell(&h).unwrap();
        h.st.set_shell(nurbs_kernel::Shell { outward: true, ..s0.clone() }, true);
        h.st.end_live();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-shell-6-outward");
        h.st.set_shell(nurbs_kernel::Shell { outward: false, thickness: 2.0, ..s0 }, true);
        h.st.end_live();
        h.settle();
        // Pick faces: the front opened too, the left side hovered
        h.st.shell_pick_toggle();
        h.click(h.screen_of(Vec3::new(-14.0, 14.0, 25.0)));
        h.settle();
        h.move_to(h.screen_of(Vec3::new(40.0, 15.0, -6.0)));
        h.steps(3);
        eprintln!("  open: {:?}", shell(&h).map(|s| s.faces.len()));
        h.shot("zero-shell-7-pick");
        h.key(egui::Key::Escape);
        h.settle();
        // an inner edge rounded after it (the floor along the back wall)
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(-6.0, 2.0, -23.0)));
        h.st.set_round(3.0, false, true);
        h.st.end_live();
        h.settle();
        h.key(egui::Key::Num1);
        h.st.select(None, false);
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        eprintln!("  errors: {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-shell-8-inner-fillet");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
        // a closed block: a cavity inside, seen in X-ray
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 60.0, y: 30.0, z: 40.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(b).unwrap().name = "Block".into();
        h.reset(d, "Shell closed");
        h.st.camera.dist *= 1.3;
        h.settle();
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(0.0, 30.0, 0.0)));
        h.settle();
        h.hold(Modifiers::ALT);
        h.key(egui::Key::S);
        h.key(egui::Key::X);
        h.hold(Modifiers::NONE);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        eprintln!("  closed: {:?} volume-ish errors {:?}", shell(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-shell-9-closed-xray");
        // asked 30 mm: the block is 30 high, it stops at the thickest
        let s0 = shell(&h).unwrap();
        h.st.set_shell(nurbs_kernel::Shell { thickness: 30.0, ..s0 }, true);
        h.st.end_live();
        h.settle();
        h.steps(10);
        h.settle();
        eprintln!("  limit: {:?} toast {:?}", shell(&h).map(|s| s.thickness), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-shell-10-limit");
    }

    if want("array-grips") {
        // the Array's grips in the view (Romain 20 nov., 19 h 01: "des
        // poignées pour manipuler directement l'influence des array"): the
        // vent's line, its first copy dragged (the step), its arrow pulled
        // (more copies), a grid's rows pulled; the operation window stays
        // where it was put while the view turns; round a disc, the arrow
        // turned back to 180° and the first copy brought further (fewer)
        use nurbs_app::state::Handle;
        let mut d = Doc::default();
        let plate = d.add(Op::Add, Prim::Box { x: 90.0, y: 8.0, z: 60.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(plate).unwrap().name = "Plate".into();
        let vent = d.add(Op::Carve, Prim::Profile { x: 5.0, y: 10.0, z: 16.0 }, DVec3::new(-36.0, 5.0, -12.0), DQuat::IDENTITY);
        d.feature_mut(vent).unwrap().name = "Vent".into();
        d.feature_mut(vent).unwrap().profile = Some(nurbs_kernel::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], smooth: vec![false; 4], corner: vec![2.5; 4], tension: vec![], open: false, spline: false });
        h.reset(d, "Array grips");
        h.st.camera.dist *= 1.2;
        h.st.camera.pitch += 0.25;
        h.settle();
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(-33.5, 8.0, -12.0)));
        h.st.set_round(0.8, false, true);
        h.st.end_live();
        h.settle();
        h.key(egui::Key::Num1);
        h.st.select(None, false);
        h.click(h.screen_of(Vec3::new(-36.0, 5.0, -12.0)));
        h.settle();
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        let arr = |h: &Harness| h.st.selected_array().and_then(|f| f.array.clone()).unwrap();
        // where a grip is on screen (an arrow: three quarters along it)
        let grip = |h: &Harness, which: Handle| -> Pos2 {
            let g = h.st.array_grips().into_iter().find(|g| g.handle == which).expect("grip");
            match g.from {
                None => h.screen_of(g.at.as_vec3()),
                Some(f) => {
                    let (a, b) = (h.screen_of(f.as_vec3()), h.screen_of(g.at.as_vec3()));
                    a + (b - a) * 0.75
                }
            }
        };
        let origin = |h: &Harness| h.st.array_marks().unwrap().1[0];
        eprintln!("  array: {:?}", arr(&h));
        let p = grip(&h, Handle::ArrayStep(0));
        h.move_to(p);
        h.steps(3);
        h.shot("zero-array-grips-1-hover");
        // the first copy dragged out to 11 mm from the original
        let o = origin(&h);
        let q = h.screen_of((o + DVec3::X * 11.0).as_vec3());
        h.drag(p, q, 10, false);
        h.settle();
        h.shot("zero-array-grips-2-step");
        h.press(q, false);
        h.settle();
        eprintln!("  step: {:?}", arr(&h).step);
        // the arrow pulled out by three steps: 3 more
        let p = grip(&h, Handle::ArrayCount(0));
        let a = arr(&h);
        let q = p + (h.screen_of((o + a.step * 3.0).as_vec3()) - h.screen_of(o.as_vec3()));
        h.drag(p, q, 12, false);
        h.settle();
        h.shot("zero-array-grips-3-count");
        h.press(q, false);
        h.settle();
        eprintln!("  count: {}", arr(&h).count);
        // a grid: its rows' arrow pulled by one row
        let a = arr(&h);
        h.st.set_array(nurbs_kernel::Array { kind: nurbs_kernel::ArrayKind::Grid, count2: 2, step2: DVec3::new(0.0, 0.0, 20.0), ..a }, true);
        h.st.end_live();
        h.settle();
        let p = grip(&h, Handle::ArrayCount(1));
        let q = p + (h.screen_of((o + DVec3::Z * 20.0).as_vec3()) - h.screen_of(o.as_vec3()));
        h.drag(p, q, 10, false);
        h.settle();
        h.shot("zero-array-grips-4-rows");
        h.press(q, false);
        h.settle();
        eprintln!("  rows: {}", arr(&h).count2);
        // the view turned: the window stays where it was put
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        let before = h.ctx.memory(|m| m.area_rect(egui::Id::new("op-pop")));
        h.shot("zero-array-grips-5-window");
        h.st.camera.yaw += 0.6;
        h.st.camera.dist *= 0.85;
        h.settle();
        h.steps(3);
        let after = h.ctx.memory(|m| m.area_rect(egui::Id::new("op-pop")));
        h.shot("zero-array-grips-6-turned");
        eprintln!("  window before {:?} after {:?}", before.map(|r| r.min), after.map(|r| r.min));
        // round a disc: 8, the arrow turned back to 180°, then the first
        // copy brought further round (fewer copies)
        let mut d = Doc::default();
        let disc = d.add(Op::Add, Prim::Cylinder { radius: 40.0, height: 8.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(disc).unwrap().name = "Disc".into();
        let boss = d.add(Op::Add, Prim::Cylinder { radius: 5.0, height: 6.0 }, DVec3::new(30.0, 8.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(boss).unwrap().name = "Boss".into();
        h.reset(d, "Array grips round");
        h.st.camera.dist *= 1.15;
        h.st.camera.pitch += 0.3;
        h.settle();
        h.st.selection = vec![boss];
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        let a = arr(&h);
        h.st.set_array(nurbs_kernel::Array { kind: nurbs_kernel::ArrayKind::Circle, count: 8, ..a }, true);
        h.st.end_live();
        h.settle();
        let p = grip(&h, Handle::ArrayAngle);
        h.move_to(p);
        h.steps(3);
        h.shot("zero-array-grips-7-round");
        // along the arc, from the end (360°) back to 180°
        let a = arr(&h);
        let o = origin(&h);
        let c = DVec3::new(a.centre.x, o.y, a.centre.z);
        let r0 = o - c;
        h.press(p, true);
        for i in 1..=12 {
            let ang = (360.0 - 15.0 * i as f64).to_radians();
            let w = c + DQuat::from_axis_angle(DVec3::Y, ang) * r0 * 1.15;
            h.move_to(h.screen_of(w.as_vec3()));
        }
        h.settle();
        h.shot("zero-array-grips-8-angle");
        let w = c + DQuat::from_axis_angle(DVec3::Y, 180f64.to_radians()) * r0 * 1.15;
        h.press(h.screen_of(w.as_vec3()), false);
        h.settle();
        eprintln!("  angle: {} count {}", arr(&h).angle, arr(&h).count);
        // the first copy taken to 45°: 180 / 45 + 1 = 5
        let p = grip(&h, Handle::ArrayCount(0));
        let a0 = arr(&h).step_angle();
        h.press(p, true);
        for i in 1..=8 {
            let ang = (a0 + (45.0 - a0) * i as f64 / 8.0).to_radians();
            h.move_to(h.screen_of((c + DQuat::from_axis_angle(DVec3::Y, ang) * r0).as_vec3()));
        }
        h.settle();
        h.shot("zero-array-grips-9-fewer");
        let w = c + DQuat::from_axis_angle(DVec3::Y, 45f64.to_radians()) * r0;
        h.press(h.screen_of(w.as_vec3()), false);
        h.settle();
        eprintln!("  angle: {} count {}", arr(&h).angle, arr(&h).count);
        eprintln!("  errors: {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("align-window") {
        // Align (3ds Max's, Alt + A): a bracket turned 30° to the right of
        // the block, picked, Align, the block clicked; centre on centre,
        // then on the ground along Y with the block's orientation (Apply),
        // its Min against the block's Max along X (Apply), centred along Z
        // (OK)
        let mut d = test_part();
        let b = d.add(Op::Add, Prim::Box { x: 12.0, y: 8.0, z: 10.0 }, DVec3::new(48.0, 6.0, -26.0), DQuat::from_rotation_y(30f64.to_radians()));
        d.feature_mut(b).unwrap().name = "Bracket".into();
        h.reset(d, "Test part");
        h.st.camera.dist *= 1.35;
        h.settle();
        let rect = |h: &Harness, k: &str, i: usize| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((k, i)))).expect("drawn");
        h.click(h.screen_of(Vec3::new(48.0, 14.0, -26.0)));
        h.settle();
        h.st.begin_align();
        let block = h.screen_of(Vec3::new(-12.0, 8.0, 15.0));
        h.move_to(block);
        h.steps(3);
        h.shot("zero-alignwin-1-pick");
        h.click(block);
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-alignwin-2-center");
        // first square with the block and on the ground: Y only, Min on
        // Min, the block's orientation (Apply)
        h.click(rect(&h, "align-axis", 0).center());
        h.click(rect(&h, "align-axis", 2).center());
        if let Some(a) = h.st.align.as_mut() {
            a.cur = nurbs_app::align::AlignPoint::Min;
            a.tgt = nurbs_app::align::AlignPoint::Min;
            a.orient = true;
        }
        h.st.align_update();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-alignwin-3-orient");
        h.click(rect(&h, "align-btn", 1).center());
        h.settle();
        // X: the bracket's Min on the block's Max (Apply)
        h.click(rect(&h, "align-axis", 0).center());
        if let Some(a) = h.st.align.as_mut() {
            a.cur = nurbs_app::align::AlignPoint::Min;
            a.tgt = nurbs_app::align::AlignPoint::Max;
        }
        h.st.align_update();
        h.settle();
        h.click(rect(&h, "align-btn", 1).center());
        h.settle();
        // Z: centre on centre (OK)
        h.click(rect(&h, "align-axis", 2).center());
        if let Some(a) = h.st.align.as_mut() {
            a.cur = nurbs_app::align::AlignPoint::Center;
            a.tgt = nurbs_app::align::AlignPoint::Center;
        }
        h.st.align_update();
        h.settle();
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-alignwin-4-x-z");
        h.click(rect(&h, "align-btn", 2).center());
        h.settle();
        h.st.select(None, false);
        h.move_to(pos2(800.0, 120.0));
        h.steps(3);
        h.shot("zero-alignwin-5-done");
        let f = h.st.doc.feature(b).unwrap();
        eprintln!("  bracket origin {:?} rot {:?}", f.origin, f.rot.to_euler(glam::EulerRot::YXZ));
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
        // Cancel puts it back
        h.st.selection = vec![b];
        h.st.begin_align();
        h.click(block);
        h.settle();
        let moved = h.st.doc.feature(b).unwrap().origin;
        h.click(rect(&h, "align-btn", 0).center());
        h.settle();
        eprintln!("  cancel: moved to {:?}, back to {:?}", moved, h.st.doc.feature(b).unwrap().origin);
    }

    if want("marking") {
        // the marking menu (right button): on a shape, its material arc, a
        // quick flick, on a picked edge, in empty space
        h.reset(test_part(), "Test part");
        let boss = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
        h.rpress(boss, true);
        h.steps(15);
        h.move_to(boss + vec2(70.0, 0.0));
        h.steps(2);
        h.shot("zero-marking-1-shape");
        // up: the material arc, then the third ball (Orange)
        h.move_to(boss + vec2(0.0, -60.0));
        h.steps(12);
        let ball = boss + vec2((-0.17f32).sin() * 150.0, -(-0.17f32).cos() * 150.0 * 0.86);
        h.move_to(ball);
        h.steps(3);
        h.shot("zero-marking-2-materials");
        h.rpress(ball, false);
        h.settle();
        h.shot("zero-marking-3-orange");
        eprintln!("  boss material {}", h.st.doc.features[2].material);
        // a quick flick to the right: Make it Carve, at once
        h.rpress(boss, true);
        h.move_to(boss + vec2(40.0, 0.0));
        h.move_to(boss + vec2(80.0, 0.0));
        h.rpress(boss + vec2(80.0, 0.0), false);
        h.steps(3);
        h.shot("zero-marking-4-flick");
        h.settle();
        eprintln!("  boss op {:?}", h.st.doc.features[2].op);
        h.st.undo_doc();
        h.settle();
        // Edge mode: on an edge, Fillet
        h.key(egui::Key::F10);
        let e = h.screen_of(Vec3::new(-12.0, 20.0, 15.0));
        h.rpress(e, true);
        h.steps(15);
        h.move_to(e + vec2(0.0, -70.0));
        h.steps(2);
        h.shot("zero-marking-5-edge");
        h.rpress(e + vec2(0.0, -70.0), false);
        h.settle();
        h.shot("zero-marking-6-fillet");
        // empty space: new shapes, Frame all, Snap
        h.key(egui::Key::F8);
        let empty = pos2(1150.0, 300.0);
        h.rpress(empty, true);
        h.steps(15);
        eprintln!("  empty at {empty:?}: open {} ctx {:?}", h.st.marking.is_open(), h.st.marking.menu.as_ref().map(|m| m.ctx));
        h.move_to(empty + vec2(60.0, 0.0));
        h.steps(2);
        h.shot("zero-marking-7-empty");
        h.key(egui::Key::Escape);
        h.rpress(empty + vec2(60.0, 0.0), false);
        h.steps(2);
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("combos") {
        // Maya's selection combos on clicks and the three marking menus in
        // the Forme tab (Romain 18 Dec.: what SDF and Poly had on the
        // common base and Forme lacked): plain replaces, Shift toggles,
        // Ctrl takes away, Ctrl + Shift adds; the right button alone the
        // modes, Shift + right the mode's tools, Ctrl + right convert.
        // Each line says what is picked; "!!" when it is not what is meant.
        let mut doc = test_part();
        let cube = named(&mut doc, Op::Add, Prim::Box { x: 14.0, y: 14.0, z: 14.0 }, DVec3::new(44.0, 0.0, 0.0), DQuat::IDENTITY, "Cube");
        h.reset(doc, "Test part");
        let none = Modifiers::NONE;
        let (shift, ctrl) = (Modifiers::SHIFT, Modifiers::CTRL);
        let both = Modifiers::SHIFT | Modifiers::CTRL;
        fn say(what: &str, got: usize, want: usize) {
            eprintln!("  {} {what}: {got} picked (meant {want})", if got == want { "ok" } else { "!!" });
        }
        let click = |h: &mut Harness, m: Modifiers, p: Pos2| {
            h.hold(m);
            h.click(p);
            h.hold(Modifiers::NONE);
            // (not a double-click with the next one)
            h.steps(30);
        };
        // ---- Face mode
        h.key_now(egui::Key::Num3);
        let top = h.screen_of(Vec3::new(-12.0, 20.0, 10.0));
        let front = h.screen_of(Vec3::new(-12.0, 7.0, 15.0));
        let boss = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
        let empty = pos2(1180.0, 250.0);
        click(&mut h, none, top);
        say("face, click", h.st.face_sel.len(), 1);
        click(&mut h, shift, front);
        say("face, Shift + click another", h.st.face_sel.len(), 2);
        click(&mut h, shift, top);
        say("face, Shift + click a picked one", h.st.face_sel.len(), 1);
        click(&mut h, both, top);
        click(&mut h, both, top);
        say("face, Ctrl + Shift + click twice", h.st.face_sel.len(), 2);
        click(&mut h, ctrl, boss);
        say("face, Ctrl + click one not picked", h.st.face_sel.len(), 2);
        click(&mut h, both, boss);
        say("face, Ctrl + Shift + click a third", h.st.face_sel.len(), 3);
        h.move_to(empty);
        h.shot("combos/01-faces");
        click(&mut h, ctrl, front);
        say("face, Ctrl + click a picked one", h.st.face_sel.len(), 2);
        click(&mut h, shift, empty);
        say("face, Shift + click on nothing", h.st.face_sel.len(), 2);
        click(&mut h, none, empty);
        say("face, click on nothing", h.st.face_sel.len(), 0);
        // ---- Edge mode: clicks, a loop by a double-click, taken away
        h.key_now(egui::Key::Num2);
        let e1 = h.screen_of(Vec3::new(-12.0, 20.0, 15.0));
        let e2 = h.screen_of(Vec3::new(-20.0, 10.0, 15.0));
        click(&mut h, none, e1);
        click(&mut h, shift, e2);
        say("edge, click and Shift + click", h.st.edge_sel.len(), 2);
        click(&mut h, ctrl, e1);
        say("edge, Ctrl + click the first", h.st.edge_sel.len(), 1);
        click(&mut h, both, e1);
        say("edge, Ctrl + Shift + click it back", h.st.edge_sel.len(), 2);
        let rim = h.screen_of(Vec3::new(10.0, 30.0, 7.0));
        h.hold(shift);
        h.click(rim);
        h.click(rim);
        h.hold(none);
        h.steps(30);
        let with_loop = h.st.edge_sel.len();
        eprintln!("  {} edge, Shift + double-click the boss's rim: {with_loop} picked (meant more than 2)", if with_loop > 2 { "ok" } else { "!!" });
        h.move_to(empty);
        h.shot("combos/02-edges-loop");
        h.hold(ctrl);
        h.click(rim);
        h.click(rim);
        h.hold(none);
        h.steps(30);
        say("edge, Ctrl + double-click the rim", h.st.edge_sel.len(), 2);
        // ---- Vertex mode
        h.key_now(egui::Key::Num1);
        let v1 = h.screen_of(Vec3::new(-20.0, 20.0, 15.0));
        let v2 = h.screen_of(Vec3::new(20.0, 20.0, 15.0));
        click(&mut h, none, v1);
        click(&mut h, shift, v2);
        say("vertex, click and Shift + click", h.st.vert_sel.len(), 2);
        click(&mut h, ctrl, v1);
        say("vertex, Ctrl + click the first", h.st.vert_sel.len(), 1);
        click(&mut h, both, v1);
        click(&mut h, both, v1);
        say("vertex, Ctrl + Shift + click it twice", h.st.vert_sel.len(), 2);
        // ---- Object mode: the part (one Object of four shapes), the cube
        h.key_now(egui::Key::Num4);
        let part = h.screen_of(Vec3::new(-12.0, 20.0, 10.0));
        let cube_at = h.screen_of(Vec3::new(44.0, 14.0, 0.0));
        click(&mut h, none, part);
        let one = h.st.selection.len();
        click(&mut h, shift, cube_at);
        say("object, click the part and Shift + click the cube", h.st.selection.len(), one + 1);
        click(&mut h, shift, part);
        say("object, Shift + click the part again", h.st.selection.len(), 1);
        click(&mut h, both, part);
        click(&mut h, both, part);
        say("object, Ctrl + Shift + click the part twice", h.st.selection.len(), one + 1);
        click(&mut h, ctrl, cube_at);
        say("object, Ctrl + click the cube", h.st.selection.len(), one);
        click(&mut h, ctrl, cube_at);
        say("object, Ctrl + click the cube again", h.st.selection.len(), one);
        click(&mut h, shift, cube_at);
        h.move_to(empty);
        h.shot("combos/03-objects");
        // ---- the three menus
        // the right button alone: the modes, as before
        click(&mut h, none, empty);
        h.rpress(cube_at, true);
        h.steps(15);
        h.move_to(cube_at + vec2(0.0, 30.0));
        h.steps(2);
        eprintln!("  right alone: {:?}", h.st.marking.menu.as_ref().map(|m| m.ctx));
        h.shot("combos/04-menu-modes");
        h.key(egui::Key::Escape);
        h.rpress(cube_at, false);
        h.steps(2);
        // Shift + right on the cube in Object mode: its tools, Sub
        h.hold(shift);
        h.rpress(cube_at, true);
        h.steps(15);
        h.move_to(cube_at + vec2(0.0, 70.0));
        h.steps(2);
        eprintln!("  Shift + right on the cube: {:?}", h.st.marking.menu.as_ref().map(|m| m.ctx));
        h.shot("combos/05-menu-object-tools");
        h.rpress(cube_at + vec2(0.0, 70.0), false);
        h.hold(none);
        h.settle();
        let op = h.st.doc.feature(cube).map(|f| f.op);
        eprintln!("  {} Sub from the menu: the cube is {op:?}", if op == Some(Op::Carve) { "ok" } else { "!!" });
        h.st.undo_doc();
        h.settle();
        // Face mode: two faces picked, Shift + right on one: Inset on both
        h.key_now(egui::Key::Num3);
        click(&mut h, none, top);
        click(&mut h, shift, front);
        let before = h.st.doc.features.len();
        h.hold(shift);
        h.rpress(front, true);
        h.steps(15);
        h.move_to(front + vec2(70.0, 0.0));
        h.steps(2);
        eprintln!("  Shift + right on a picked face: {:?}, {} faces kept", h.st.marking.menu.as_ref().map(|m| m.ctx), h.st.face_sel.len());
        h.shot("combos/06-menu-face-tools");
        h.rpress(front + vec2(70.0, 0.0), false);
        h.hold(none);
        h.settle();
        let made = h.st.doc.features.len() - before;
        eprintln!("  {} Inset from the menu: {made} steps made (meant 2), errors {:?}", if made == 2 { "ok" } else { "!!" }, h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("combos/07-insets");
        while h.st.doc.features.len() > before {
            h.st.undo_doc();
        }
        h.settle();
        h.key(egui::Key::Escape);
        h.st.select_tool();
        // Ctrl + right on a face: To Edges
        h.key_now(egui::Key::Num3);
        click(&mut h, none, boss);
        h.hold(ctrl);
        h.rpress(boss, true);
        h.steps(15);
        h.move_to(boss + vec2(0.0, -70.0));
        h.steps(2);
        eprintln!("  Ctrl + right on a face: {:?}", h.st.marking.menu.as_ref().map(|m| m.ctx));
        h.shot("combos/08-menu-convert");
        h.rpress(boss + vec2(0.0, -70.0), false);
        h.hold(none);
        h.steps(3);
        eprintln!("  {} To Edges: mode {:?}, {} edges", if h.st.sel_mode == SelMode::Edge && !h.st.edge_sel.is_empty() { "ok" } else { "!!" }, h.st.sel_mode, h.st.edge_sel.len());
        h.shot("combos/09-converted");
        // Edge mode: two edges, Shift + right on one not picked takes it
        // alone; on a picked one: Fillet on both
        click(&mut h, none, e1);
        click(&mut h, shift, e2);
        let before = h.st.doc.features.len();
        h.hold(shift);
        h.rpress(e2, true);
        h.steps(15);
        h.move_to(e2 + vec2(0.0, -70.0));
        h.steps(2);
        eprintln!("  Shift + right on a picked edge: {:?}, {} edges kept", h.st.marking.menu.as_ref().map(|m| m.ctx), h.st.edge_sel.len());
        h.shot("combos/10-menu-edge-tools");
        h.rpress(e2 + vec2(0.0, -70.0), false);
        h.hold(none);
        h.settle();
        let fillet = h.st.doc.features.last().and_then(|f| f.round.as_ref().map(|r| (r.edges.len(), r.size, r.chamfer)));
        eprintln!("  {} Fillet from the menu: {} step, {fillet:?}, errors {:?}", if h.st.doc.features.len() == before + 1 && fillet.map(|f| f.0) == Some(2) { "ok" } else { "!!" }, h.st.doc.features.len() - before, h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("combos/11-fillet");
        // the fillet selected, Object mode: Shift + right on its face, its
        // own menu, Turn off
        let id = h.st.doc.features.last().map(|f| f.id).unwrap();
        h.key_now(egui::Key::Num4);
        h.st.select(Some(id), false);
        h.steps(2);
        // (clear of the selection's small bar over the fillet's left end)
        let on_fillet = h.screen_of(Vec3::new(-6.0, 19.41, 14.41));
        h.hold(shift);
        h.rpress(on_fillet, true);
        h.steps(15);
        h.move_to(on_fillet + vec2(0.0, -70.0));
        h.steps(2);
        eprintln!("  Shift + right on the selected fillet: {:?}", h.st.marking.menu.as_ref().map(|m| m.ctx));
        h.shot("combos/12-menu-operation");
        h.rpress(on_fillet + vec2(0.0, -70.0), false);
        h.hold(none);
        h.settle();
        let on = h.st.doc.feature(id).map(|f| f.visible);
        eprintln!("  {} Turn off from the menu: on {on:?}", if on == Some(false) { "ok" } else { "!!" });
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("prims") {
        // The round primitives (Romain 18 Dec., the list's point 5): Sphere,
        // Capsule, Torus, Cone drawn with the pointer (on the ground and on
        // the block's top), the cone's card (its top radius typed), the
        // Boss made a taper from its card, then Sub by quick creation on
        // four posts (a dimple, a capsule through, a groove, a
        // countersink), Ctrl + Z / Y.
        let mut doc = test_part();
        let mut posts = vec![];
        for (i, (x, z)) in [(52.0, -12.0), (72.0, -12.0), (52.0, 12.0), (72.0, 12.0)].into_iter().enumerate() {
            posts.push(named(&mut doc, Op::Add, Prim::Box { x: 14.0, y: 10.0, z: 14.0 }, DVec3::new(x, 0.0, z), DQuat::IDENTITY, &format!("Post {}", i + 1)));
        }
        let boss = doc.features.iter().find(|f| f.name == "Boss").map(|f| f.id).unwrap();
        h.reset(doc, "Prims");
        h.key_now(egui::Key::Num4);
        h.settle();
        // (framed once the first model is there and any flight is over)
        h.st.camera.frame(Vec3::new(-62.0, 0.0, -38.0), Vec3::new(82.0, 38.0, 42.0));
        h.steps(30);
        h.settle();
        let at = |h: &Harness, x: f32, y: f32, z: f32| h.screen_of(Vec3::new(x, y, z));
        let report = |h: &Harness, what: &str| {
            let m = h.st.model.as_ref();
            let f = h.st.doc.features.last().unwrap();
            let errs = m.map(|m| m.errors.clone()).unwrap_or_default();
            eprintln!("  {} {what}: {} {:?} {:?} at {:?}; {} features, {} faces, errors {errs:?}", if errs.is_empty() { "ok" } else { "!!" }, f.name, f.op, f.prim, f.origin, h.st.doc.features.len(), m.map_or(0, |m| m.faces.len()));
        };
        let row = |h: &Harness, label: &str| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::SLIDER_ROW, label.to_string()))));
        let type_in = |h: &mut Harness, label: &str, v: &str| -> bool {
            let Some(r) = row(h, label) else { return false };
            h.click(pos2(r.max.x - 39.0, r.min.y + 13.0));
            h.steps(2);
            h.key_now(egui::Key::End);
            for _ in 0..8 {
                h.key(egui::Key::Backspace);
            }
            h.type_text(v);
            h.key(egui::Key::Enter);
            h.settle();
            true
        };
        // 1. a sphere on the ground: the drag is its radius, the release ends it
        let look = |h: &mut Harness, lo: [f32; 3], hi: [f32; 3]| {
            h.st.camera.frame(Vec3::from(lo), Vec3::from(hi));
            h.steps(4);
        };
        look(&mut h, [-60.0, 0.0, -20.0], [40.0, 30.0, 50.0]);
        h.st.arm(PrimKind::Sphere);
        let c = at(&h, -8.0, 0.0, 34.0);
        h.move_to(c);
        h.steps(2);
        h.shot("prims/01-sphere-armed");
        h.drag(c, at(&h, -1.0, 0.0, 34.0), 10, false);
        h.steps(2);
        h.shot("prims/02-sphere-radius");
        h.press(at(&h, -1.0, 0.0, 34.0), false);
        h.settle();
        report(&h, "sphere drawn");
        // 2. a capsule on the block's top: radius, then its height
        look(&mut h, [-25.0, 0.0, -20.0], [25.0, 40.0, 20.0]);
        h.st.arm(PrimKind::Capsule);
        let c = at(&h, -12.0, 20.0, -8.0);
        h.drag(c, at(&h, -9.0, 20.0, -8.0), 8, true);
        let up = at(&h, -12.0, 38.0, -8.0);
        h.move_to(up);
        h.settle();
        h.shot("prims/03-capsule-height");
        h.click(up);
        h.settle();
        report(&h, "capsule drawn on the block");
        // 3. a torus on the ground: radius, then its tube
        look(&mut h, [10.0, 0.0, 10.0], [50.0, 20.0, 50.0]);
        h.st.arm(PrimKind::Torus);
        let c = at(&h, 30.0, 0.0, 30.0);
        h.drag(c, at(&h, 40.0, 0.0, 30.0), 10, true);
        let up = at(&h, 30.0, 6.0, 30.0);
        h.move_to(up);
        h.settle();
        h.shot("prims/04-torus-tube");
        h.click(up);
        h.settle();
        report(&h, "torus drawn");
        // 4. a cone on the ground: radius, height
        look(&mut h, [-60.0, 0.0, 0.0], [-30.0, 30.0, 40.0]);
        h.st.arm(PrimKind::Cone);
        let c = at(&h, -46.0, 0.0, 22.0);
        h.drag(c, at(&h, -38.0, 0.0, 22.0), 10, true);
        let up = at(&h, -46.0, 18.0, 22.0);
        h.move_to(up);
        h.settle();
        h.click(up);
        h.settle();
        report(&h, "cone drawn");
        let cone = h.st.doc.features.last().unwrap().id;
        // its card: the top radius typed (a point, then 3 mm)
        look(&mut h, [-62.0, 0.0, -38.0], [82.0, 38.0, 42.0]);
        h.st.tool = Tool::Select;
        h.st.selection = vec![cone];
        h.settle();
        h.shot("prims/05-cone-card");
        let typed = type_in(&mut h, "Top radius", "3");
        let p = h.st.doc.feature(cone).unwrap().prim;
        eprintln!("  {} the cone's top radius typed 3: {:?}", if typed && matches!(p, Prim::Cone { top, .. } if (top - 3.0).abs() < 1e-6) { "ok" } else { "!!" }, p);
        h.shot("prims/06-cone-top-3");
        // 5. the Boss made a taper from its card
        h.st.selection = vec![boss];
        h.settle();
        let typed = type_in(&mut h, "Top radius", "4");
        let p = h.st.doc.feature(boss).unwrap().prim;
        let errs = h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        eprintln!("  {} the Boss's top radius typed 4: {:?}, errors {errs:?}", if typed && matches!(p, Prim::Cone { radius, top, .. } if (top - 4.0).abs() < 1e-6 && (radius - 7.0).abs() < 1e-6) && errs.is_empty() { "ok" } else { "!!" }, p);
        h.shot("prims/07-boss-taper");
        // 6. Sub by quick creation on the four posts
        h.st.mode = Op::Carve;
        for (post, kind) in posts.iter().zip([PrimKind::Sphere, PrimKind::Capsule, PrimKind::Torus, PrimKind::Cone]) {
            h.st.selection = vec![*post];
            h.st.quick_add(kind);
            h.settle();
            report(&h, &format!("quick {} into {}", kind.label(), h.st.doc.feature(*post).unwrap().name));
        }
        h.st.mode = Op::Add;
        h.st.selection.clear();
        h.settle();
        h.shot("prims/08-all");
        h.st.camera.frame(Vec3::new(44.0, 0.0, -20.0), Vec3::new(80.0, 12.0, 20.0));
        h.settle();
        h.shot("prims/09-subs-close");
        // 7. Ctrl + Z until the four Subs are gone (the selection's own
        // steps come between them), then Ctrl + Y as many times
        let n = h.st.doc.features.len();
        let mut presses = 0;
        h.hold(Modifiers::CTRL);
        while h.st.doc.features.len() + 4 > n && presses < 16 {
            h.key(egui::Key::Z);
            presses += 1;
        }
        h.hold(Modifiers::NONE);
        h.settle();
        let after_undo = h.st.doc.features.len();
        let plain = posts.iter().all(|p| h.st.doc.feature(*p).is_some());
        h.hold(Modifiers::CTRL);
        for _ in 0..presses {
            h.key(egui::Key::Y);
        }
        h.hold(Modifiers::NONE);
        h.settle();
        let errs = h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        eprintln!("  {} Ctrl + Z ×{presses}: {n} → {after_undo} features (posts kept {plain}), Ctrl + Y ×{presses}: {}, errors {errs:?}", if after_undo + 4 == n && plain && h.st.doc.features.len() == n && errs.is_empty() { "ok" } else { "!!" }, h.st.doc.features.len());
        // 8. close-ups: the sphere, the cone, the capsule on the block
        h.st.camera.frame(Vec3::new(-60.0, 0.0, -36.0), Vec3::new(-20.0, 40.0, 36.0));
        h.settle();
        h.shot("prims/10-sphere-cone-capsule");
        if let Ok(p) = std::env::var("FORME_SAVE") {
            let _ = std::fs::write(&p, serde_json::to_string_pretty(&h.st.doc).unwrap());
        }
    }

    if want("blend") {
        // Blend on Add / Sub (Romain 18 Dec., the list's point 6): where a
        // shape meets the part rounded, live. The Boss picked, the top
        // bar's BLEND pill (2 mm), its card's Blend typed 4; the Hole's rims
        // 1 mm; the Slot asked 0.8 (its notch in the Boss stops it: the
        // largest that works, said); BLEND on with nothing picked: a new
        // cylinder on the Block blended from the start; the Boss moved (its
        // blend follows); Ctrl + Z / Y.
        let doc = test_part();
        let id_of = |d: &Doc, n: &str| d.features.iter().find(|f| f.name == n).map(|f| f.id).unwrap();
        let (hole, boss, slot) = (id_of(&doc, "Hole"), id_of(&doc, "Boss"), id_of(&doc, "Slot"));
        h.reset(doc, "Blend");
        h.key_now(egui::Key::Num4);
        h.settle();
        let frame = |h: &mut Harness| {
            h.st.camera.frame(Vec3::new(-26.0, 0.0, -20.0), Vec3::new(26.0, 32.0, 20.0));
            h.steps(4);
            h.settle();
        };
        frame(&mut h);
        let blend_sub = nurbs_kernel::model::BLEND_SUB;
        let faces = |h: &Harness, id: u32| h.st.model.as_ref().map_or(0, |m| m.faces.iter().filter(|f| f.tag.is_some_and(|t| t.feature == id && t.sub == blend_sub)).count());
        let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        let blend_of = |h: &Harness, id: u32| h.st.doc.feature(id).map_or(-1.0, |f| f.blend);
        let row = |h: &Harness, label: &str| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::SLIDER_ROW, label.to_string()))));
        let type_in = |h: &mut Harness, label: &str, v: &str| -> bool {
            let Some(r) = row(h, label) else { return false };
            h.click(pos2(r.max.x - 39.0, r.min.y + 13.0));
            h.steps(2);
            h.key_now(egui::Key::End);
            for _ in 0..8 {
                h.key(egui::Key::Backspace);
            }
            h.type_text(v);
            h.key(egui::Key::Enter);
            h.settle();
            true
        };
        let pill = |h: &Harness| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new("blend-pill")));
        let pick = |h: &mut Harness, p: Vec3| {
            let q = h.screen_of(p);
            h.click(q);
            h.steps(20);
            h.settle();
        };
        // 1. the Boss picked (a click takes its whole Object, a
        // double-click enters it: the Boss alone), BLEND clicked: 2 mm
        // round its foot
        pick(&mut h, Vec3::new(10.0, 28.0, 6.9));
        let whole = h.st.selection.clone();
        h.steps(30);
        let at = h.screen_of(Vec3::new(10.0, 28.0, 6.9));
        h.click(at);
        h.click(at);
        h.steps(3);
        h.settle();
        eprintln!("  {} the Boss picked: a click {whole:?} (its Object), a double-click {:?} (Boss {boss})", if h.st.selection == vec![boss] { "ok" } else { "!!" }, h.st.selection);
        h.shot("blend/01-boss-picked");
        match pill(&h) {
            Some(r) => {
                h.click(r.center());
                h.settle();
            }
            None => eprintln!("  !! no BLEND pill"),
        }
        let (b, n, e) = (blend_of(&h, boss), faces(&h, boss), errs(&h));
        eprintln!("  {} BLEND clicked: the Boss's blend {b}, {n} blend faces, errors {e:?}", if (b - 2.0).abs() < 1e-9 && n >= 1 && e.is_empty() { "ok" } else { "!!" });
        h.shot("blend/02-boss-blend-2");
        // 2. its card's Blend typed 4
        let typed = type_in(&mut h, "Blend", "4");
        let (b, n, e) = (blend_of(&h, boss), faces(&h, boss), errs(&h));
        eprintln!("  {} Blend typed 4: {b}, {n} blend faces, errors {e:?}", if typed && (b - 4.0).abs() < 1e-9 && n >= 1 && e.is_empty() { "ok" } else { "!!" });
        h.st.camera.frame(Vec3::new(2.0, 14.0, -10.0), Vec3::new(20.0, 30.0, 10.0));
        h.settle();
        h.shot("blend/03-boss-blend-4-close");
        frame(&mut h);
        // 3. the Hole's rims, 1 mm (picked from the outliner's state)
        h.st.selection = vec![hole];
        h.settle();
        let typed = type_in(&mut h, "Blend", "1");
        let (b, n, e) = (blend_of(&h, hole), faces(&h, hole), errs(&h));
        eprintln!("  {} the Hole's Blend 1: {b}, {n} blend faces (both rims), errors {e:?}", if typed && (b - 1.0).abs() < 1e-9 && n >= 2 && e.is_empty() { "ok" } else { "!!" });
        // 4. the Slot asked 0.8: its 1 mm notch in the Boss stops it, the
        // largest that works kept and said
        h.st.selection = vec![slot];
        h.settle();
        let typed = type_in(&mut h, "Blend", "0.8");
        h.steps(10);
        h.settle();
        let (b, n, e) = (blend_of(&h, slot), faces(&h, slot), errs(&h));
        let toast = h.st.toast.as_ref().map(|t| t.text.clone()).unwrap_or_default();
        eprintln!("  {} the Slot asked 0.8: {b} kept, {n} blend faces, toast {toast:?}, errors {e:?}", if typed && b > 0.1 && b < 0.8 && n >= 1 && toast.contains("largest blend") && e.is_empty() { "ok" } else { "!!" });
        h.st.selection.clear();
        h.settle();
        h.shot("blend/04-hole-and-slot");
        h.st.camera.orbit(0.0, -150.0);
        h.settle();
        h.shot("blend/05-from-below");
        h.st.camera.orbit(0.0, 150.0);
        frame(&mut h);
        // 5. BLEND with nothing picked: the new shapes' (on already since
        // the Boss's click, as ADD / SUB set the new shapes' too; clicked
        // off, then on again at the last blend typed)
        h.st.selection.clear();
        h.settle();
        let was = h.st.blend_next;
        for _ in 0..2 {
            if let Some(r) = pill(&h) {
                h.click(r.center());
                h.settle();
            }
        }
        eprintln!("  {} BLEND with nothing picked: new shapes' blend {was} then {} (toast {:?})", if was > 0.0 && h.st.blend_next == h.st.blend_size && h.st.blend_next > 0.0 { "ok" } else { "!!" }, h.st.blend_next, h.st.toast.as_ref().map(|t| t.text.clone()));
        h.st.arm(PrimKind::Cylinder);
        let c = h.screen_of(Vec3::new(-14.0, 20.0, 9.0));
        h.drag(c, h.screen_of(Vec3::new(-11.0, 20.0, 9.0)), 8, true);
        let up = h.screen_of(Vec3::new(-14.0, 30.0, 9.0));
        h.move_to(up);
        h.settle();
        h.click(up);
        h.settle();
        let pin = h.st.doc.features.last().unwrap().id;
        let (b, n, e) = (blend_of(&h, pin), faces(&h, pin), errs(&h));
        eprintln!("  {} a cylinder drawn on the Block: blend {b}, {n} blend faces, errors {e:?}", if b > 0.0 && n == 1 && e.is_empty() { "ok" } else { "!!" });
        h.shot("blend/06-new-pin-blended");
        // 6. the Boss moved: its blend follows
        h.st.tool = Tool::Select;
        h.st.selection = vec![boss];
        h.st.edit("Move", |d| {
            if let Some(f) = d.feature_mut(boss) {
                f.origin.z -= 5.0;
            }
        });
        h.settle();
        let (n, e) = (faces(&h, boss), errs(&h));
        eprintln!("  {} the Boss moved 5 along -Z: {n} blend faces, errors {e:?}", if n >= 1 && e.is_empty() { "ok" } else { "!!" });
        h.st.selection.clear();
        h.settle();
        h.shot("blend/07-boss-moved");
        // 7. Ctrl + Z until the Boss has no blend, then Ctrl + Y as often
        let before = blend_of(&h, boss);
        let mut presses = 0;
        h.hold(Modifiers::CTRL);
        while blend_of(&h, boss) > 0.0 && presses < 24 {
            h.key(egui::Key::Z);
            presses += 1;
        }
        h.hold(Modifiers::NONE);
        h.settle();
        let (b0, n0) = (blend_of(&h, boss), faces(&h, boss));
        h.hold(Modifiers::CTRL);
        for _ in 0..presses {
            h.key(egui::Key::Y);
        }
        h.hold(Modifiers::NONE);
        h.settle();
        let (b1, n1, e) = (blend_of(&h, boss), faces(&h, boss), errs(&h));
        eprintln!("  {} Ctrl + Z ×{presses}: the Boss's blend {b0} ({n0} faces), Ctrl + Y: {b1} ({n1} faces), errors {e:?}", if b0 == 0.0 && n0 == 0 && b1 == before && n1 >= 1 && e.is_empty() { "ok" } else { "!!" });
        if let Ok(p) = std::env::var("FORME_SAVE") {
            let _ = std::fs::write(&p, serde_json::to_string_pretty(&h.st.doc).unwrap());
        }
    }

    if want("shapes-many") {
        // Several shapes set together (Romain 18 Dec.: what the SDF tab's
        // "n shapes" window does, for NURBS shapes): four posts, one
        // taller, picked with Shift + click: the strip's "4 shapes" card;
        // Height typed (all four), Width by its slider held (one undo
        // step), Sub then Ctrl + Z; two cylinders: Radius and Height; a
        // post and a cylinder: Height only; a curve with them: no card.
        let mut doc = Doc::default();
        let mut posts = vec![];
        for (i, (x, z)) in [(-30.0, -18.0), (30.0, -18.0), (-30.0, 18.0), (30.0, 18.0)].into_iter().enumerate() {
            let h0 = if i == 3 { 26.0 } else { 20.0 };
            posts.push(named(&mut doc, Op::Add, Prim::Box { x: 6.0, y: h0, z: 6.0 }, DVec3::new(x, 0.0, z), DQuat::IDENTITY, &format!("Post {}", i + 1)));
        }
        let c1 = named(&mut doc, Op::Add, Prim::Cylinder { radius: 4.0, height: 12.0 }, DVec3::new(-8.0, 0.0, 34.0), DQuat::IDENTITY, "Pin 1");
        let c2 = named(&mut doc, Op::Add, Prim::Cylinder { radius: 5.0, height: 18.0 }, DVec3::new(10.0, 0.0, 34.0), DQuat::IDENTITY, "Pin 2");
        h.reset(doc, "Posts");
        h.key_now(egui::Key::Num4);
        h.st.camera.frame(Vec3::new(-40.0, 0.0, -22.0), Vec3::new(40.0, 28.0, 40.0));
        h.settle();
        let (none, shift) = (Modifiers::NONE, Modifiers::SHIFT);
        let click = |h: &mut Harness, m: Modifiers, p: Pos2| {
            h.hold(m);
            h.click(p);
            h.hold(Modifiers::NONE);
            h.steps(30);
        };
        let mid = |h: &Harness, id: u32| {
            let f = h.st.doc.feature(id).unwrap();
            h.screen_of((f.origin + DVec3::Y * f.prim.height() * 0.5).as_vec3())
        };
        let strip = |h: &Harness| h.ctx.memory(|m| m.area_rect(egui::Id::new("op-pop")));
        let row = |h: &Harness, label: &str| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::SLIDER_ROW, label.to_string()))));
        let dims = |h: &Harness, ids: &[u32]| -> Vec<[f64; 3]> {
            ids.iter()
                .map(|id| match h.st.doc.feature(*id).unwrap().prim {
                    Prim::Box { x, y, z } | Prim::Profile { x, y, z } => [x, y, z],
                    Prim::Cylinder { radius, height } => [radius, height, radius],
                    _ => [0.0; 3],
                })
                .collect()
        };
        let all = |v: &[[f64; 3]], k: usize, want: f64| v.iter().all(|d| (d[k] - want).abs() < 1e-6);
        // 1. the four posts
        let p0 = mid(&h, posts[0]);
        click(&mut h, none, p0);
        eprintln!("  one post picked: {} selected, the card of several {}", h.st.selection.len(), h.st.shapes_together().len());
        for id in &posts[1..] {
            let p = mid(&h, *id);
            click(&mut h, shift, p);
        }
        h.steps(3);
        let n = h.st.shapes_together().len();
        eprintln!("  {} four posts picked: {} selected, the card's shapes {n}, the strip {:?}", if n == 4 && strip(&h).is_some() { "ok" } else { "!!" }, h.st.selection.len(), strip(&h).map(|r| r.size()));
        h.shot("shapes-many/01-four-posts-mixed");
        // 2. Height typed: all four
        let undo0 = h.st.undo_labels().len();
        match row(&h, "Height") {
            Some(r) => {
                let field = pos2(r.max.x - 39.0, r.min.y + 13.0);
                h.click(field);
                h.steps(2);
                // (the cursor at the text's end, wherever the click put it)
                h.key_now(egui::Key::End);
                for _ in 0..8 {
                    h.key(egui::Key::Backspace);
                }
                h.type_text("24");
                h.key(egui::Key::Enter);
                h.settle();
                let d = dims(&h, &posts);
                eprintln!("  {} Height typed 24: {:?}, undo steps + {}", if all(&d, 1, 24.0) { "ok" } else { "!!" }, d.iter().map(|x| x[1]).collect::<Vec<_>>(), h.st.undo_labels().len() - undo0);
            }
            None => eprintln!("  !! no Height row"),
        }
        h.shot("shapes-many/02-height-typed");
        // 3. Width by its slider, held and dragged: one undo step
        let undo1 = h.st.undo_labels().len();
        match row(&h, "Width") {
            Some(r) => {
                let at = |t: f32| pos2(r.min.x + 5.0 + t * (r.width() - 10.0), r.max.y - 11.0);
                let s0 = strip(&h);
                h.press(at(0.6), true);
                let mut seen = vec![];
                for i in 1..=10 {
                    h.move_to(at(0.6 + 0.03 * i as f32));
                    h.steps(2);
                    seen.push(dims(&h, &posts)[0][0]);
                }
                h.shot("shapes-many/03-width-held");
                let moved = strip(&h).zip(s0).map(|(a, b)| a.min - b.min);
                h.press(at(0.9), false);
                h.settle();
                let d = dims(&h, &posts);
                let w = d[0][0];
                eprintln!("  {} Width dragged: {:?} then {:?}, undo steps + {} {:?}, the strip moved {moved:?}", if all(&d, 0, w) && (w - 6.0).abs() > 0.5 && h.st.undo_labels().len() == undo1 + 1 { "ok" } else { "!!" }, seen, d.iter().map(|x| x[0]).collect::<Vec<_>>(), h.st.undo_labels().len() - undo1, h.st.undo_labels().last());
            }
            None => eprintln!("  !! no Width row"),
        }
        h.shot("shapes-many/04-width-set");
        // 4. Sub on all of them, then Ctrl + Z
        if let Some(r) = row(&h, "Width") {
            // (Add / Sub / Intersect is the row just above Width)
            let sub = pos2(r.center().x, r.min.y - 18.0);
            h.click(sub);
            h.settle();
            let ops: Vec<Op> = posts.iter().map(|id| h.st.doc.feature(*id).unwrap().op).collect();
            eprintln!("  {} Sub clicked: {ops:?}", if ops.iter().all(|o| *o == Op::Carve) { "ok" } else { "!!" });
            h.shot("shapes-many/05-sub");
            h.hold(Modifiers::CTRL);
            h.key(egui::Key::Z);
            h.hold(none);
            h.settle();
            let ops: Vec<Op> = posts.iter().map(|id| h.st.doc.feature(*id).unwrap().op).collect();
            eprintln!("  {} Ctrl + Z: {ops:?}, still {} picked", if ops.iter().all(|o| *o == Op::Add) { "ok" } else { "!!" }, h.st.selection.len());
        }
        // 5. the two pins: Radius and Height
        let (a, b) = (mid(&h, c1), mid(&h, c2));
        click(&mut h, none, a);
        click(&mut h, shift, b);
        h.steps(3);
        let two = h.st.shapes_together();
        eprintln!("  {} two pins: the card's shapes {:?}", if two.len() == 2 && two.contains(&c1) && two.contains(&c2) { "ok" } else { "!!" }, two);
        h.shot("shapes-many/06-two-pins");
        if let Some(r) = row(&h, "Radius").filter(|_| two.len() == 2) {
            let field = pos2(r.max.x - 39.0, r.min.y + 13.0);
            h.click(field);
            h.steps(2);
            // (the cursor at the text's end, wherever the click put it)
            h.key_now(egui::Key::End);
            for _ in 0..8 {
                h.key(egui::Key::Backspace);
            }
            h.type_text("3");
            h.key(egui::Key::Enter);
            h.settle();
            let d = dims(&h, &[c1, c2]);
            eprintln!("  {} Radius typed 3: {:?}, heights kept {:?}", if all(&d, 0, 3.0) && d[0][1] == 12.0 && d[1][1] == 18.0 { "ok" } else { "!!" }, d.iter().map(|x| x[0]).collect::<Vec<_>>(), d.iter().map(|x| x[1]).collect::<Vec<_>>());
        } else {
            eprintln!("  !! no Radius row");
        }
        h.shot("shapes-many/07-pins-radius");
        // 6. a post and a pin: Height only
        // (nothing selected first: the selection's small bar lay over the post)
        h.st.selection.clear();
        h.steps(3);
        let (a, b) = (mid(&h, posts[0]), mid(&h, c1));
        click(&mut h, none, a);
        click(&mut h, shift, b);
        h.steps(3);
        // (rows kept from the frames before are not this card's: the card
        // is asked by what it holds)
        let f: Vec<&str> = h.st.shapes_together().iter().map(|id| h.st.doc.feature(*id).unwrap().prim.kind().label()).collect();
        eprintln!("  {} a post and a pin: {f:?}", if f.len() == 2 { "ok" } else { "!!" });
        h.shot("shapes-many/08-post-and-pin");
        if let Some(r) = row(&h, "Height").filter(|_| f.len() == 2) {
            let field = pos2(r.max.x - 39.0, r.min.y + 13.0);
            h.click(field);
            h.steps(2);
            // (the cursor at the text's end, wherever the click put it)
            h.key_now(egui::Key::End);
            for _ in 0..8 {
                h.key(egui::Key::Backspace);
            }
            h.type_text("15");
            h.key(egui::Key::Enter);
            h.settle();
            let d = dims(&h, &[posts[0], c1]);
            eprintln!("  {} Height typed 15 on both: {:?}, the pin's radius kept {}", if all(&d, 1, 15.0) && d[1][0] == 3.0 { "ok" } else { "!!" }, d.iter().map(|x| x[1]).collect::<Vec<_>>(), d[1][0]);
        }
        // 7. a whole Object of several shapes (the test part): its name,
        // Add / Sub / Intersect mixed, Height
        eprintln!("  errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
        h.reset(test_part(), "Test part");
        h.key_now(egui::Key::Num4);
        let p = h.screen_of(Vec3::new(-12.0, 7.0, 15.0));
        click(&mut h, none, p);
        h.steps(3);
        eprintln!("  the test part clicked: {} selected, the card's shapes {}, the strip {:?}", h.st.selection.len(), h.st.shapes_together().len(), strip(&h).map(|r| r.size()));
        h.shot("shapes-many/09-whole-object");
        // 7. whole model errors, the undo list
        eprintln!("  errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("inset-curved") {
        // Inset on curved faces (Romain 23 nov., 22 h 05: "Si possible que
        // le Inset fonctionne sur face courbé"): the Boss's side clicked
        // with the Inset tool (a band 2 mm in from its rims), raised by
        // its arrow, then sunk; a fillet's face inset and sunk; the
        // Hole's wall inset and pushed into the block
        // (the Boss 2 mm along +X, off the Slot: a side notched by it is
        // refused for now)
        let mut doc = test_part();
        if let Some(b) = doc.features.iter_mut().find(|f| f.name == "Boss") {
            b.origin.x = 12.0;
        }
        h.reset(doc, "Test part");
        h.key(egui::Key::Num4);
        h.st.camera.frame(Vec3::new(-20.0, 0.0, -15.0), Vec3::new(20.0, 30.0, 15.0));
        h.steps(2);
        h.st.arm_push(PushKind::Inset, None);
        let side = Vec3::new(12.0, 25.0, 7.0);
        let a = h.screen_of(side);
        h.move_to(a);
        h.steps(2);
        h.click(a);
        h.settle();
        let ex = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.push.as_ref().map(|p| (f.name.clone(), p.inset, p.depth))).collect::<Vec<_>>();
        eprintln!("  inset {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-inset-curved-1-band");
        if std::env::var_os("FORME_SAVE").is_some() {
            let path = format!("{}/inset-curved.fnurbs", h.out);
            eprintln!("  saved {path}: {:?}", std::fs::write(&path, h.st.doc.to_json()));
        }
        // its arrow dragged out 1.5 mm
        if let Some(hs) = h.st.push_handles() {
            let a = h.screen_of(hs.tip.as_vec3() - hs.n.as_vec3() * 0.3);
            let b = h.screen_of((hs.tip + hs.n * 1.5).as_vec3() - hs.n.as_vec3() * 0.3);
            h.move_to(a);
            h.steps(2);
            h.drag(a, b, 8, true);
            h.settle();
        }
        eprintln!("  raised {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.move_to(h.screen_of(Vec3::new(0.0, -10.0, 40.0)));
        h.steps(2);
        h.shot("zero-inset-curved-2-raised");
        h.st.set_push(2.0, -1.5, true);
        h.st.end_live();
        h.settle();
        eprintln!("  sunk {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-inset-curved-3-sunk");
        // a fillet on the block's front top edge, its face inset 1 mm and sunk 1 mm
        let e = {
            let m = h.st.model.as_ref().unwrap();
            let p = Vec3::new(14.0, 20.0, 15.0);
            let near = |i: usize| m.edges[i].pts.windows(2).map(|w| {
                let (u, v) = (Vec3::from_array(w[0]), Vec3::from_array(w[1]));
                let d = v - u;
                let t = ((p - u).dot(d) / d.length_squared().max(1e-12)).clamp(0.0, 1.0);
                (u + d * t).distance(p)
            }).fold(f32::MAX, f32::min);
            (0..m.edges.len()).min_by(|a, b| near(*a).total_cmp(&near(*b))).and_then(|i| h.st.edge_ref(i))
        };
        let mut r = 0;
        h.st.edit("Fillet", |d| r = d.add_round(4.0, false, e.into_iter().collect()));
        h.settle();
        let at = h.st.model.as_ref().unwrap().faces.iter().find(|f| f.tag.map(|t| t.feature) == Some(r)).map(|f| DVec3::from_array(f.point)).unwrap();
        let mut p = 0;
        h.st.edit("Inset", |d| p = d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: r, sub: 0 }.pack(), at }, inset: 1.0, depth: -1.0, keep: false, draft: 0.0 }));
        h.st.selection = vec![p];
        h.settle();
        eprintln!("  fillet face {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-inset-curved-4-fillet-face");
        // the Hole's wall: a groove 1 mm into the block, 3 mm in from its rims
        let hole = h.st.doc.features.iter().find(|f| f.name == "Hole").map(|f| f.id).unwrap();
        let mut q = 0;
        h.st.edit("Inset", |d| q = d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: hole, sub: 0 }.pack(), at: DVec3::new(-10.0, 10.0, 5.0) }, inset: 3.0, depth: -1.0, keep: false, draft: 0.0 }));
        h.st.selection = vec![q];
        h.settle();
        eprintln!("  hole wall {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        // seen from above, into the hole
        h.st.camera.frame(Vec3::new(-16.0, 0.0, -6.0), Vec3::new(-4.0, 20.0, 6.0));
        h.st.camera.pitch = 1.15;
        h.st.camera.yaw = 0.3;
        h.move_to(egui::pos2(500.0, 860.0));
        h.steps(2);
        h.settle();
        h.shot("zero-inset-curved-5-hole-wall");
    }
    if want("extrude-curved") {
        // Extrude on a curved face: the Boss's side pulled out along its
        // normals (a thicker boss), the Hole's wall pushed in (a bigger
        // hole), a fillet's face pulled out
        h.reset(test_part(), "Test part");
        h.key(egui::Key::Num4);
        h.st.camera.frame(Vec3::new(-20.0, 0.0, -15.0), Vec3::new(20.0, 30.0, 15.0));
        h.steps(2);
        h.st.arm_push(PushKind::Extrude, None);
        let side = Vec3::new(10.0, 25.0, 7.0);
        let a = h.screen_of(side);
        let b = h.screen_of(side + Vec3::Z * 4.0);
        h.move_to(a);
        h.steps(2);
        h.drag(a, b, 8, false);
        h.settle();
        h.shot("zero-extrude-curved-1-drag");
        h.press(b, false);
        h.steps(2);
        h.settle();
        let ex = |h: &Harness| h.st.doc.features.iter().filter_map(|f| f.push.as_ref().map(|p| (f.name.clone(), p.inset, p.depth))).collect::<Vec<_>>();
        eprintln!("  extrusions {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.move_to(h.screen_of(Vec3::new(0.0, -10.0, 40.0)));
        h.steps(2);
        h.shot("zero-extrude-curved-2-out");
        // the Hole's wall pushed in 2 mm (into the block): a bigger hole
        let hole = h.st.doc.features.iter().find(|f| f.name == "Hole").map(|f| f.id).unwrap();
        let mut q = 0;
        h.st.edit("Extrude", |d| q = d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: hole, sub: 0 }.pack(), at: DVec3::new(-10.0, 10.0, 5.0) }, inset: 0.0, depth: -2.0, keep: false, draft: 0.0 }));
        h.st.selection = vec![q];
        h.settle();
        eprintln!("  hole wall pushed {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-extrude-curved-3-hole");
        // a fillet on the block's front top edge, its face pulled out 1.5 mm
        let e = {
            let m = h.st.model.as_ref().unwrap();
            let p = Vec3::new(14.0, 20.0, 15.0);
            let near = |i: usize| m.edges[i].pts.windows(2).map(|w| {
                let (u, v) = (Vec3::from_array(w[0]), Vec3::from_array(w[1]));
                let d = v - u;
                let t = ((p - u).dot(d) / d.length_squared().max(1e-12)).clamp(0.0, 1.0);
                (u + d * t).distance(p)
            }).fold(f32::MAX, f32::min);
            (0..m.edges.len()).min_by(|a, b| near(*a).total_cmp(&near(*b))).and_then(|i| h.st.edge_ref(i))
        };
        let mut r = 0;
        h.st.edit("Fillet", |d| r = d.add_round(4.0, false, e.into_iter().collect()));
        h.settle();
        let at = h.st.model.as_ref().unwrap().faces.iter().find(|f| f.tag.map(|t| t.feature) == Some(r)).map(|f| DVec3::from_array(f.point)).unwrap();
        let mut p = 0;
        h.st.edit("Extrude", |d| p = d.add_push(nurbs_kernel::Push { face: nurbs_kernel::FaceRef { tag: FaceTag { feature: r, sub: 0 }.pack(), at }, inset: 0.0, depth: 1.5, keep: false, draft: 0.0 }));
        h.st.selection = vec![p];
        h.settle();
        eprintln!("  fillet face pulled {:?} errors {:?}", ex(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-extrude-curved-4-fillet-face");
    }
    if want("tension-box") {
        // a block with its 12 edges filleted (8 sphere corners), then the
        // fillet's tension: fuller, flatter; the corners remade to fit
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Rounded box");
        h.settle();
        let mut mids = vec![];
        for (a, b) in [(20.0, 15.0), (20.0, -15.0), (-20.0, 15.0), (-20.0, -15.0)] {
            mids.push(Vec3::new(a, 10.0, b));
        }
        for (y, z) in [(0.0, 15.0), (0.0, -15.0), (20.0, 15.0), (20.0, -15.0)] {
            mids.push(Vec3::new(0.0, y, z));
        }
        for (x, y) in [(20.0, 0.0), (-20.0, 0.0), (20.0, 20.0), (-20.0, 20.0)] {
            mids.push(Vec3::new(x, y, 0.0));
        }
        let edges: Vec<EdgeRef> = {
            let m = h.st.model.as_ref().unwrap();
            mids.iter()
                .filter_map(|p| {
                    // the distance to the edge's polyline
                    let near = |i: usize| {
                        let pts: Vec<Vec3> = m.edges[i].pts.iter().map(|q| Vec3::from_array(*q)).collect();
                        pts.windows(2)
                            .map(|w| {
                                let d = w[1] - w[0];
                                let t = ((*p - w[0]).dot(d) / d.length_squared().max(1e-12)).clamp(0.0, 1.0);
                                (w[0] + d * t).distance(*p)
                            })
                            .fold(f32::MAX, f32::min)
                    };
                    let i = (0..m.edges.len()).min_by(|a, b| near(*a).total_cmp(&near(*b)))?;
                    h.st.edge_ref(i)
                })
                .collect()
        };
        let mut id = 0;
        h.st.edit("Fillet", |d| id = d.add_round(4.0, false, edges));
        h.settle();
        h.st.select(Some(id), false);
        h.st.camera.frame(Vec3::new(-20.0, 0.0, -15.0), Vec3::new(20.0, 20.0, 15.0));
        h.steps(2);
        h.settle();
        h.shot("zero-tension-box-1-circular");
        for (t, name) in [(0.75, "2-fuller"), (0.25, "3-flatter")] {
            h.st.set_round_tension(id, t, true);
            h.st.end_live();
            h.settle();
            eprintln!("  tension {t}: errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
            h.shot(&format!("zero-tension-box-{name}"));
        }
        // a corner seen close, with its edges
        h.st.select(None, false);
        h.st.camera.frame(Vec3::new(12.0, 12.0, 7.0), Vec3::new(20.0, 20.0, 15.0));
        h.steps(2);
        h.settle();
        h.shot("zero-tension-box-4-corner-flatter");
        h.st.set_round_tension(id, 0.75, true);
        h.st.end_live();
        h.settle();
        h.shot("zero-tension-box-5-corner-fuller");
    }
    if want("tension-two") || want("tension-small") {
        // two fillet sizes on a block: the top edges at 3 mm, then the
        // vertical ones at 5 mm (their corners run round under the top
        // one), circular, then each with its tension; then the other order.
        // tension-small: the vertical ones at 3 mm under top ones at 5 mm
        // (OpenCascade's corner between them follows)
        let refs = |h: &Harness, mids: &[Vec3]| -> Vec<EdgeRef> {
            let m = h.st.model.as_ref().unwrap();
            mids.iter()
                .filter_map(|p| {
                    let near = |i: usize| {
                        let pts: Vec<Vec3> = m.edges[i].pts.iter().map(|q| Vec3::from_array(*q)).collect();
                        pts.windows(2)
                            .map(|w| {
                                let d = w[1] - w[0];
                                let t = ((*p - w[0]).dot(d) / d.length_squared().max(1e-12)).clamp(0.0, 1.0);
                                (w[0] + d * t).distance(*p)
                            })
                            .fold(f32::MAX, f32::min)
                    };
                    let i = (0..m.edges.len()).min_by(|a, b| near(*a).total_cmp(&near(*b)))?;
                    h.st.edge_ref(i)
                })
                .collect()
        };
        let vert = [Vec3::new(20.0, 10.0, 15.0), Vec3::new(-20.0, 10.0, 15.0), Vec3::new(20.0, 10.0, -15.0), Vec3::new(-20.0, 10.0, -15.0)];
        let top = [Vec3::new(0.0, 20.0, 15.0), Vec3::new(0.0, 20.0, -15.0), Vec3::new(20.0, 20.0, 0.0), Vec3::new(-20.0, 20.0, 0.0)];
        let runs = [("two", 5.0, 3.0, "top-first", false, 0.5), ("two", 5.0, 3.0, "vertical-first", true, 0.5), ("two", 5.0, 3.0, "top-first-too-full", false, 0.7), ("two", 5.0, 3.0, "vertical-first-too-full", true, 0.7), ("small", 3.0, 5.0, "top-first", false, 0.5), ("small", 3.0, 5.0, "vertical-first", true, 0.5)];
        for (set, rv, rt, order, vfirst, tvert) in runs {
            if !want(&format!("tension-{set}")) {
                continue;
            }
            let mut d = Doc::default();
            d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
            h.reset(d, "Two fillets");
            h.settle();
            let (m1, r1, m2, r2) = if vfirst { (&vert, rv, &top, rt) } else { (&top, rt, &vert, rv) };
            let e1 = refs(&h, m1);
            let mut a = 0;
            h.st.edit("Fillet", |d| a = d.add_round(r1, false, e1));
            h.settle();
            let e2 = refs(&h, m2);
            let mut b = 0;
            h.st.edit("Fillet", |d| b = d.add_round(r2, false, e2));
            h.settle();
            let (tv, tt) = if vfirst { (a, b) } else { (b, a) };
            h.st.select(Some(b), false);
            h.st.camera.frame(Vec3::new(-20.0, 0.0, -15.0), Vec3::new(20.0, 20.0, 15.0));
            h.steps(2);
            h.settle();
            if order == "top-first" {
                h.shot(&format!("zero-tension-{set}-1-circular"));
                if set == "small" {
                    h.st.select(None, false);
                    h.st.camera.frame(Vec3::new(10.0, 10.0, 5.0), Vec3::new(20.0, 20.0, 15.0));
                    h.steps(2);
                    h.settle();
                    h.shot("zero-tension-small-1-circular-corner");
                    h.st.select(Some(b), false);
                    h.st.camera.frame(Vec3::new(-20.0, 0.0, -15.0), Vec3::new(20.0, 20.0, 15.0));
                    h.steps(2);
                    h.settle();
                }
            }
            h.st.set_round_tension(tt, 0.7, true);
            h.st.end_live();
            h.settle();
            h.st.set_round_tension(tv, tvert, true);
            h.st.end_live();
            h.settle();
            eprintln!("  {order}: errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
            h.shot(&format!("zero-tension-{set}-2-{order}"));
            h.st.select(None, false);
            h.st.camera.frame(Vec3::new(10.0, 10.0, 5.0), Vec3::new(20.0, 20.0, 15.0));
            h.steps(2);
            h.settle();
            h.shot(&format!("zero-tension-{set}-3-{order}-corner"));
            if tvert > 0.6 && set == "two" {
                // seen from above: the top fillet's edge round the corner
                h.st.camera.preset(nurbs_app::camera::ViewPreset::Top);
                h.st.camera.frame(Vec3::new(8.0, 18.0, 3.0), Vec3::new(20.0, 20.0, 15.0));
                h.steps(2);
                h.settle();
                h.shot(&format!("zero-tension-two-4-{order}-above"));
            }
        }
    }
    if want("reference") {
        // retopology on a mesh, step 1: the pistol (an AI-made mesh, 1.95 M
        // triangles, in cm) shown as the reference, solid then seen through
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            h.reset(Doc::default(), "Retopo");
            h.st.import_reference(&path);
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.steps(2);
            if let Some(r) = &h.st.reference {
                eprintln!("  reference {}: {} triangles, {:.1} s, box {:?} {:?}", r.name, r.triangles(), r.secs, r.lo, r.hi);
            }
            h.shot("zero-ref-0-loaded");
            // the pointer's ray against it (the BVH)
            let c = h.st.principal();
            let t0 = Instant::now();
            let hit = h.st.reference_at(c);
            eprintln!("  ray from the view's centre: {hit:?} in {:?}", t0.elapsed());
            h.st.toast = None;
            // a block and a hole in the grip, seen through the ghost
            let mut d = Doc::default();
            d.reference = h.st.doc.reference.clone();
            let b = d.add(Op::Add, Prim::Box { x: 30.0, y: 40.0, z: 20.0 }, DVec3::new(-20.0, 20.0, 0.0), DQuat::IDENTITY);
            d.feature_mut(b).unwrap().name = "Block".into();
            h.st.edit("Part", |doc| *doc = d);
            h.settle();
            h.shot("zero-ref-1-solid");
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-ref-2-ghost");
            h.st.select(None, false);
            h.st.ref_ghost = false;
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-ref-3-hidden");
            h.st.ref_shown = true;
        } else {
            eprintln!("reference: {path} not found (FORME_REF)");
        }
    }

    if want("scan") {
        // retopology, step 2: the Cylinder dragged across the muzzle's
        // holes on the scan reads each one (centre, Ø, axis, depth) and
        // makes a Carve cylinder of it; a block stands for the muzzle
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            let b = d.add(Op::Add, Prim::Box { x: 30.0, y: 46.0, z: 26.0 }, DVec3::new(44.5, 55.0, 2.0), DQuat::IDENTITY);
            d.feature_mut(b).unwrap().name = "Muzzle".into();
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            h.st.select(None, false);
            h.st.camera.yaw = 1.05;
            h.st.camera.pitch = 0.22;
            h.st.camera.frame(Vec3::new(40.0, 52.0, -14.0), Vec3::new(60.0, 104.0, 18.0));
            h.steps(2);
            let refm = h.st.reference.clone().expect("reference");
            let rim = |y: f64, z: f64| -> Vec3 {
                refm.hit(DVec3::new(100.0, y, z), DVec3::new(-1.0, 0.0, 0.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(59.0, y as f32, z as f32))
            };
            h.st.tool = Tool::Create(PrimKind::Cylinder);
            // from the hole's middle outwards: the first point on the face
            // round it, a little past
            let out = |y: f64, z: f64, way: f64| -> f64 {
                let mut q = z + way * 4.0;
                while (q - z).abs() < 12.0 && refm.hit(DVec3::new(100.0, y, q), DVec3::new(-1.0, 0.0, 0.0)).map(|p| p.0.x < 58.5).unwrap_or(true) {
                    q += way * 0.25;
                }
                q + way * 0.75
            };
            for (k, (y, z)) in [(88.5, 0.2), (68.0, -0.3)].into_iter().enumerate() {
                let (a, bq) = (h.screen_of(rim(y, out(y, z, -1.0))), h.screen_of(rim(y, out(y, z, 1.0))));
                h.move_to(a);
                h.steps(2);
                if k == 0 {
                    h.shot("zero-scan-1-armed");
                }
                h.drag(a, bq, 10, false);
                h.steps(2);
                if k == 0 {
                    h.shot("zero-scan-2-drag");
                }
                h.press(bq, false);
                h.step();
                h.settle();
                h.shot(&format!("zero-scan-{}-read", 3 + k));
            }
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.st.toast = None;
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-scan-5-ghost");
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-6-part");
            h.st.ref_shown = true;
            h.st.ref_ghost = false;
            // bosses on the side: the round button, the knob behind it
            h.st.camera.yaw = 0.35;
            h.st.camera.pitch = 0.25;
            h.st.camera.frame(Vec3::new(-46.0, 70.0, 5.0), Vec3::new(-14.0, 90.0, 18.0));
            h.steps(2);
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            h.st.tool = Tool::Create(PrimKind::Cylinder);
            // two rivets, found on screen
            let rivets: Vec<(f64, f64)> = [[630.0, 300.0], [535.0, 412.0]].iter().filter_map(|p| h.st.reference_at(*p)).map(|(q, _)| (q.x, q.y)).collect();
            eprintln!("  rivets at {rivets:.2?}");
            let mut drags = vec![(-24.25, 80.45, 3.9), (-24.25, 80.45, 5.6)];
            drags.extend(rivets.iter().map(|&(x, y)| (x, y, 1.6)));
            for (k, (x, y, half)) in drags.into_iter().enumerate() {
                let (a, bq) = (h.screen_of(side(x - half, y)), h.screen_of(side(x + half, y)));
                h.move_to(a);
                h.steps(2);
                h.drag(a, bq, 10, false);
                h.steps(2);
                if k == 0 {
                    h.shot("zero-scan-7-boss-drag");
                }
                h.press(bq, false);
                h.step();
                h.settle();
                h.shot(&format!("zero-scan-{}-boss", 8 + k));
                if k == 0 {
                    // undone: the outer step next, at the same place
                    h.st.undo_doc();
                    h.settle();
                }
            }
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.st.toast = None;
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-scan-12-boss-ghost");
            // step 3: the part coloured by its distance to the scan
            h.st.ref_ghost = false;
            h.st.set_deviation(true);
            let end = Instant::now() + Duration::from_secs(60);
            h.step();
            while h.st.dev_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(10));
            }
            h.steps(2);
            if let Some(d) = &h.st.deviation {
                eprintln!("  deviation: {} points near, {} within {} mm, median {:.3}, 95 % {:.3} mm, {} triangles, {:.0} ms", d.near, d.within, d.tol, d.p50, d.p95, d.verts.len() / 3, d.ms);
            }
            h.shot("zero-scan-13-dev-bosses");
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-14-dev-bosses-alone");
            h.st.ref_shown = true;
            h.st.camera.yaw = 1.05;
            h.st.camera.pitch = 0.22;
            h.st.camera.frame(Vec3::new(40.0, 52.0, -14.0), Vec3::new(60.0, 104.0, 18.0));
            h.steps(2);
            h.shot("zero-scan-15-dev-muzzle");
            h.st.dev_range = 2.0;
            h.st.dev_tol = 0.1;
            h.st.model_gen += 1;
            h.step();
            while h.st.dev_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(10));
            }
            h.steps(2);
            h.shot("zero-scan-16-dev-muzzle-2mm");
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} at {:.2?} axis {:.3?}", f.name, f.op, f.prim, f.origin, f.rot * DVec3::Y);
            }
        }
    }

    if want("scan-plane") {
        // retopology, step 4: the Cube and the Sketch start on the scan's
        // flat face under the pointer (else its tangent plane): the side's
        // large face, a slanted face of the grip, the top's slope
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            let top = |x: f64, z: f64| -> Vec3 { refm.hit(DVec3::new(x, 200.0, z), DVec3::new(0.0, -1.0, 0.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, 100.0, z as f32)) };
            // the pointer rests: the flat face is searched
            let rest = |h: &mut Harness, p: egui::Pos2| {
                std::thread::sleep(Duration::from_millis(100));
                h.move_to(p);
                h.steps(2);
            };
            let plane = |h: &Harness, p: egui::Pos2| h.st.start_plane([p.x, p.y]).map(|(pl, _, _)| format!("{} n {:.3?}", pl.label(), pl.n));
            // 1. the side's large flat face: a Cube
            h.st.camera.yaw = 0.45;
            h.st.camera.pitch = 0.3;
            h.st.camera.frame(Vec3::new(-30.0, 66.0, 0.0), Vec3::new(18.0, 100.0, 18.0));
            h.steps(2);
            h.st.tool = Tool::Create(PrimKind::Box);
            let a = h.screen_of(side(-9.0, 79.0));
            rest(&mut h, a);
            eprintln!("  side: {:?}", plane(&h, a));
            h.shot("zero-scan-plane-1-hover");
            let b = h.screen_of(side(3.0, 89.0));
            h.drag(a, b, 10, true);
            h.settle();
            h.shot("zero-scan-plane-2-base");
            // the height: the pointer over the base's centre, raised along
            // its normal
            // (seen head-on, the pointer goes up the screen)
            let raised = |h: &Harness, by: f64| -> egui::Pos2 {
                let c = h.st.creation.as_ref().expect("creation");
                let m = c.plane.at([(c.a[0] + c.b[0]) * 0.5, (c.a[1] + c.b[1]) * 0.5]);
                let eye = h.st.view().eye.as_dvec3();
                let f = pos2(c.height_from[0], c.height_from[1]);
                if c.plane.n.dot((m - eye).normalize()).abs() > 0.94 {
                    return pos2(f.x, f.y - (by / h.st.mm_per_point(m)) as f32);
                }
                f + (h.screen_of((m + c.plane.n * by).as_vec3()) - h.screen_of(m.as_vec3()))
            };
            let up = raised(&h, 5.0);
            h.move_to(up);
            h.settle();
            h.click(up);
            h.settle();
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.steps(2);
            h.shot("zero-scan-plane-3-cube");
            // 2. where the scan is round (the button's rim): its tangent plane
            h.st.tool = Tool::Create(PrimKind::Box);
            let rim = h.screen_of(side(-24.25 + 4.4, 80.45));
            rest(&mut h, rim);
            eprintln!("  button's rim: {:?}", plane(&h, rim));
            h.shot("zero-scan-plane-4-tangent");
            // 3. a slanted face of the grip (14° off the side): a Cube on it
            h.st.camera.yaw = 0.2;
            h.st.camera.pitch = 0.15;
            h.st.camera.frame(Vec3::new(-40.0, 15.0, -2.0), Vec3::new(-12.0, 48.0, 14.0));
            h.steps(2);
            let a = h.screen_of(side(-27.0, 29.0));
            rest(&mut h, a);
            eprintln!("  grip: {:?}", plane(&h, a));
            h.shot("zero-scan-plane-5-slant-hover");
            let b = h.screen_of(side(-23.0, 37.0));
            h.drag(a, b, 10, true);
            h.settle();
            let up = raised(&h, 3.0);
            h.move_to(up);
            h.settle();
            h.click(up);
            h.settle();
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.steps(2);
            h.shot("zero-scan-plane-6-slant-cube");
            // 4. a Sketch on the top's slope (8.5° off level)
            h.st.camera.yaw = 0.5;
            h.st.camera.pitch = 0.75;
            h.st.camera.frame(Vec3::new(-24.0, 92.0, -8.0), Vec3::new(8.0, 106.0, 14.0));
            h.steps(2);
            h.key(egui::Key::L);
            let pts = [top(-14.0, 4.5), top(-6.0, 4.5), top(-6.0, 8.0), top(-14.0, 8.0)].map(|w| h.screen_of(w));
            rest(&mut h, pts[0]);
            eprintln!("  top: {:?}", plane(&h, pts[0]));
            h.shot("zero-scan-plane-7-top-hover");
            for p in pts {
                h.click(p);
            }
            // closed on its first point (as placed, on the grid)
            let first = h.st.sketch.as_ref().map(|k| h.screen_of(k.plane.at(k.pts[0]).as_vec3())).unwrap_or(pts[0]);
            h.move_to(first);
            h.steps(2);
            h.click(first);
            let up = raised(&h, 2.5);
            h.move_to(up);
            h.settle();
            h.click(up);
            h.settle();
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.steps(2);
            h.shot("zero-scan-plane-8-top-sketch");
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-plane-9-part");
            h.st.ref_shown = true;
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} at {:.2?} up {:.3?}", f.name, f.op, f.prim, f.origin, f.rot * DVec3::Y);
            }
        }
    }

    if want("scan-slot") {
        // retopology, step 5: the Slot (S) dragged along the vents of the
        // scan, end to end (a block stands for the front part, so the slots
        // cut it), then the Cube drawn on the scan corner to corner across
        // the square button (a block): each read when let go; on a plain
        // face the Cube goes on to its height
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            let f = d.add(Op::Add, Prim::Box { x: 18.0, y: 37.0, z: 24.8 }, DVec3::new(47.0, 63.0, 0.0), DQuat::IDENTITY);
            d.feature_mut(f).unwrap().name = "Front".into();
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            let toast = |h: &Harness| h.st.toast.as_ref().map(|t| t.text.clone()).unwrap_or_default();
            // 1. the four vents
            h.st.camera.yaw = 0.3;
            h.st.camera.pitch = 0.2;
            h.st.camera.frame(Vec3::new(34.0, 62.0, 4.0), Vec3::new(56.0, 100.0, 16.0));
            h.steps(2);
            h.key(egui::Key::S);
            for (k, yc) in [70.0, 77.6, 85.6, 93.4].into_iter().enumerate() {
                let (a, b) = (h.screen_of(side(40.6, yc)), h.screen_of(side(49.6, yc)));
                h.move_to(a);
                h.steps(2);
                if k == 0 {
                    h.shot("zero-scan-slot-1-armed");
                }
                h.drag(a, b, 10, false);
                h.steps(2);
                if k == 0 {
                    h.shot("zero-scan-slot-2-drag");
                }
                h.press(b, false);
                h.step();
                h.settle();
                eprintln!("  vent {k}: {}", toast(&h));
                if k == 0 {
                    h.shot("zero-scan-slot-3-read");
                }
            }
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.st.toast = None;
            h.steps(2);
            h.shot("zero-scan-slot-4-vents");
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-scan-slot-5-ghost");
            h.st.ref_ghost = false;
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-slot-6-part");
            h.st.ref_shown = true;
            // 2. the square button: the Cube drawn across it, corner to corner
            h.st.camera.yaw = 0.35;
            h.st.camera.pitch = 0.3;
            h.st.camera.frame(Vec3::new(-24.0, 68.0, 8.0), Vec3::new(-3.0, 88.0, 18.0));
            h.steps(2);
            h.st.tool = Tool::Create(PrimKind::Box);
            // from just outside a corner to just outside the other (shot
            // scan-box: from 2 mm outside)
            let (a, b) = (h.screen_of(side(-16.25, 75.25)), h.screen_of(side(-9.75, 81.25)));
            h.move_to(a);
            h.steps(2);
            h.drag(a, b, 10, false);
            h.steps(2);
            h.shot("zero-scan-slot-7-box-drag");
            h.press(b, false);
            h.step();
            h.settle();
            eprintln!("  button: {}", toast(&h));
            h.shot("zero-scan-slot-8-block");
            // 3. a plain face: nothing read, the Cube goes on to its height
            h.st.toast = None;
            h.st.tool = Tool::Create(PrimKind::Box);
            let (a, b) = (h.screen_of(side(-5.0, 76.0)), h.screen_of(side(1.0, 84.0)));
            h.move_to(a);
            h.steps(2);
            h.drag(a, b, 10, true);
            h.settle();
            eprintln!("  plain face: phase {:?}, toast {:?}", h.st.creation.as_ref().map(|c| c.phase), toast(&h));
            h.shot("zero-scan-slot-9-plain");
            h.key(egui::Key::Escape);
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.st.toast = None;
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-slot-10-block-alone");
            h.st.ref_shown = true;
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} at {:.2?} up {:.3?} corner {:?}", f.name, f.op, f.prim, f.origin, f.rot * DVec3::Y, f.profile.as_ref().map(|p| p.corner.clone()));
            }
        }
    }

    if want("cube-scan") {
        // the Cube over the scan (Romain 25 nov., 7 h 24: "supprime l'effet
        // de détection auto… le plan de pose, par rapport à la cam et
        // l'objet… à échelle et aligné centre par rapport à l'objet /
        // scan"): drawn on the world plane facing the view through the
        // scan's middle, its depth starting at the scan's under the outline,
        // centred on it; from the Front view, then in 3D, then a click
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            eprintln!("  scan {:.2?} to {:.2?}", refm.lo, refm.hi);
            let mid = ((refm.lo + refm.hi) * 0.5).as_vec3();
            let show = |h: &Harness, what: &str| {
                for f in h.st.doc.features.iter().filter(|f| f.is_solid()) {
                    let (lo, hi) = (f.origin, f.origin + f.rot * DVec3::new(0.0, f.prim.height(), 0.0));
                    eprintln!("  {what}: {} {:?} from {:.2?} to {:.2?}", f.name, f.prim, lo, hi);
                }
            };
            let chip = |h: &Harness| h.st.creation.as_ref().map(|c| format!("{} fit {:?} height {:.2} origin {:.2?}", c.plane.label(), c.fit, c.height, c.plane.origin)).unwrap_or_default();
            // 1. Front view: over the receiver's side
            h.st.camera.preset(nurbs_app::camera::ViewPreset::Front);
            h.st.camera.frame(Vec3::new(-40.0, 55.0, mid.z), Vec3::new(30.0, 100.0, mid.z));
            h.steps(2);
            h.st.tool = Tool::Create(PrimKind::Box);
            let a = h.screen_of(Vec3::new(-9.0, 79.0, mid.z));
            let b = h.screen_of(Vec3::new(3.0, 89.0, mid.z));
            h.move_to(a);
            h.steps(2);
            eprintln!("  hover: {:?}", h.st.start_plane([a.x, a.y]).map(|(p, _, _)| p.label()));
            h.shot("zero-cube-scan-1-hover");
            h.drag(a, b, 10, true);
            h.settle();
            eprintln!("  released: {}", chip(&h));
            h.shot("zero-cube-scan-2-depth");
            // the pointer moved a little: it stays at the scan's depth
            h.move_to(b + vec2(0.0, -4.0));
            h.settle();
            eprintln!("  near: {}", chip(&h));
            h.click(b + vec2(0.0, -4.0));
            h.settle();
            show(&h, "front");
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.steps(2);
            // seen from the side and above
            h.st.camera.ortho = false;
            h.st.camera.yaw = 0.9;
            h.st.camera.pitch = 0.35;
            h.st.camera.frame(Vec3::new(-40.0, 55.0, -30.0), Vec3::new(30.0, 100.0, 30.0));
            h.steps(2);
            h.shot("zero-cube-scan-3-seen");
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-cube-scan-4-ghost");
            h.st.ref_ghost = false;
            // 2. in 3D over the front block, pushed deeper than the scan
            h.st.camera.yaw = 0.45;
            h.st.camera.pitch = 0.3;
            h.st.camera.frame(Vec3::new(10.0, 55.0, -20.0), Vec3::new(60.0, 100.0, 20.0));
            h.steps(2);
            h.st.tool = Tool::Create(PrimKind::Box);
            let a = h.screen_of(Vec3::new(24.0, 70.0, mid.z));
            let b = h.screen_of(Vec3::new(42.0, 84.0, mid.z));
            h.move_to(a);
            h.steps(2);
            h.drag(a, b, 10, true);
            h.settle();
            eprintln!("  3d released: {}", chip(&h));
            h.move_to(b + vec2(0.0, -40.0));
            h.settle();
            eprintln!("  3d pushed: {}", chip(&h));
            h.shot("zero-cube-scan-5-pushed");
            h.click(b + vec2(0.0, -40.0));
            h.settle();
            // 3. a click: 20 mm across, the scan's depth there
            h.st.tool = Tool::Create(PrimKind::Box);
            let c = h.screen_of(Vec3::new(-25.0, 68.0, mid.z));
            h.move_to(c);
            h.steps(2);
            h.click(c);
            h.settle();
            show(&h, "all");
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.steps(2);
            h.shot("zero-cube-scan-6-three");
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-cube-scan-7-alone");
            h.st.ref_shown = true;
        }
    }

    if want("scan-box") {
        // the Cube read on the scan from a loose drag: the square button
        // from 2 mm outside its corners (the plate under it, whose edges
        // pass 1.5 mm outside it, is not taken for its sides), then the
        // small pocket by the vents (3.3 mm deep, a groove along its side)
        // from 1 mm outside its corners
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            let f = d.add(Op::Add, Prim::Box { x: 12.0, y: 14.0, z: 25.0 }, DVec3::new(32.0, 70.0, 0.0), DQuat::IDENTITY);
            d.feature_mut(f).unwrap().name = "Side".into();
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            let toast = |h: &Harness| h.st.toast.as_ref().map(|t| t.text.clone()).unwrap_or_default();
            // (name, its corners, the margin outside them, whether the drag
            // goes from the top left corner (the face is flat there), the
            // view)
            for (k, (name, lo, hi, margin, flip, from, to)) in [
                ("button", (-15.75, 75.75), (-10.25, 80.75), 2.0, false, Vec3::new(-24.0, 68.0, 8.0), Vec3::new(-3.0, 88.0, 18.0)),
                ("pocket", (30.25, 74.25), (33.75, 78.25), 1.0, true, Vec3::new(18.0, 62.0, 4.0), Vec3::new(46.0, 90.0, 16.0)),
            ]
            .into_iter()
            .enumerate()
            {
                h.st.camera.yaw = 0.35;
                h.st.camera.pitch = 0.3;
                h.st.camera.frame(from, to);
                h.steps(2);
                h.st.tool = Tool::Create(PrimKind::Box);
                let (a, b) = if flip {
                    (h.screen_of(side(lo.0 - margin, hi.1 + margin)), h.screen_of(side(hi.0 + margin, lo.1 - margin)))
                } else {
                    (h.screen_of(side(lo.0 - margin, lo.1 - margin)), h.screen_of(side(hi.0 + margin, hi.1 + margin)))
                };
                h.move_to(a);
                h.steps(2);
                h.drag(a, b, 10, false);
                h.steps(2);
                h.shot(&format!("zero-scan-box-{}-{name}-drag", 3 * k + 1));
                h.press(b, false);
                h.step();
                h.settle();
                eprintln!("  {name}: {}", toast(&h));
                h.shot(&format!("zero-scan-box-{}-{name}-read", 3 * k + 2));
                h.st.tool = Tool::Select;
                h.st.select(None, false);
                h.st.toast = None;
                h.st.ref_shown = false;
                h.steps(2);
                h.shot(&format!("zero-scan-box-{}-{name}-alone", 3 * k + 3));
                h.st.ref_shown = true;
            }
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} at {:.2?} up {:.3?} corner {:?}", f.name, f.op, f.prim, f.origin, f.rot * DVec3::Y, f.profile.as_ref().map(|p| p.corner.clone()));
            }
        }
    }

    if want("scan-steps") {
        // the round button in two steps (a ring, a cap on it) read in one
        // drag across the ring, rim to rim: two cylinders round one axis;
        // then the deviation
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            let toast = |h: &Harness| h.st.toast.as_ref().map(|t| t.text.clone()).unwrap_or_default();
            h.st.camera.yaw = 0.4;
            h.st.camera.pitch = 0.45;
            h.st.camera.frame(Vec3::new(-33.0, 72.0, 8.0), Vec3::new(-17.0, 89.0, 18.0));
            h.steps(2);
            h.st.tool = Tool::Create(PrimKind::Cylinder);
            // across the ring, 1 mm off its middle (at -25.3, 80.5)
            let (a, b) = (h.screen_of(side(-30.7, 79.5)), h.screen_of(side(-19.9, 79.5)));
            h.move_to(a);
            h.steps(2);
            h.drag(a, b, 10, false);
            h.steps(2);
            h.shot("zero-scan-steps-1-drag");
            h.press(b, false);
            h.step();
            h.settle();
            eprintln!("  button: {}", toast(&h));
            h.shot("zero-scan-steps-2-read");
            h.st.tool = Tool::Select;
            h.st.select(None, false);
            h.st.toast = None;
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-scan-steps-3-ghost");
            h.st.ref_ghost = false;
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-steps-4-alone");
            h.st.ref_shown = true;
            h.st.set_deviation(true);
            let end = Instant::now() + Duration::from_secs(60);
            h.step();
            while h.st.dev_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(10));
            }
            h.steps(2);
            if let Some(d) = &h.st.deviation {
                eprintln!("  deviation: {} points near, {} within {} mm, median {:.3}, 95 % {:.3} mm", d.near, d.within, d.tol, d.p50, d.p95);
            }
            h.shot("zero-scan-steps-5-deviation");
            h.st.set_deviation(false);
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} at {:.2?} axis {:.3?}", f.name, f.op, f.prim, f.origin, f.rot * DVec3::Y);
            }
        }
    }

    if want("scan-primary") {
        // the "scan → shapes" button's first stage: the primary shapes (the
        // big blocks) read as slabs seen from the scan's side, made as Cube
        // and Sketch steps; through the ghost, alone, then the deviation
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let toast = |h: &Harness| h.st.toast.as_ref().map(|t| t.text.clone()).unwrap_or_default();
            let wait_dev = |h: &mut Harness| {
                let end = Instant::now() + Duration::from_secs(90);
                h.step();
                while h.st.dev_busy() && Instant::now() < end {
                    h.step();
                    std::thread::sleep(Duration::from_millis(10));
                }
                h.steps(2);
            };
            h.st.camera.yaw = 0.55;
            h.st.camera.pitch = 0.3;
            if let Some(m) = &h.st.reference {
                let (lo, hi) = (m.lo.as_vec3(), m.hi.as_vec3());
                h.st.camera.frame(lo, hi);
            }
            h.steps(2);
            h.shot("zero-scan-primary-0-scan");
            h.st.read_primaries();
            h.step();
            h.settle();
            eprintln!("  primary: {}", toast(&h));
            wait_dev(&mut h);
            h.st.set_deviation(false);
            h.st.ref_ghost = true;
            h.steps(2);
            h.shot("zero-scan-primary-1-ghost");
            h.st.ref_ghost = false;
            h.st.ref_shown = false;
            h.st.toast = None;
            h.steps(2);
            h.shot("zero-scan-primary-2-alone");
            h.st.set_deviation(true);
            wait_dev(&mut h);
            if let Some(d) = &h.st.deviation {
                eprintln!("  deviation: {} points near, {} within {} mm, median {:.3}, 95 % {:.3} mm", d.near, d.within, d.tol, d.p50, d.p95);
            }
            h.shot("zero-scan-primary-3-deviation");
            h.st.camera.yaw = 0.0;
            h.st.camera.pitch = 0.0;
            h.steps(2);
            h.shot("zero-scan-primary-4-side");
            h.st.camera.yaw = std::f32::consts::PI;
            h.steps(2);
            h.shot("zero-scan-primary-5-other-side");
            h.st.set_deviation(false);
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} at {:.2?}", f.name, f.op, f.prim, f.origin);
            }
            if let Some(m) = &h.st.model {
                eprintln!("  model: {} errors {:?}", m.faces.len(), m.errors);
            }
        }
    }

    if want("scan-fillet") {
        // retopology, step 6: a block laid on the receiver's back (its side
        // and top on the scan's), the edge between them picked and Fit to
        // scan: the scan read in slices across it, the fillet made at the
        // radius read; the deviation before and after; then the square
        // button's block (read as in step 5), its four top edges fitted
        let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
        if std::path::Path::new(&path).exists() {
            let mut d = Doc::default();
            d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
            let f = d.add(Op::Add, Prim::Box { x: 5.5, y: 21.3, z: 26.4 }, DVec3::new(-7.25, 80.0, 0.0), DQuat::IDENTITY);
            d.feature_mut(f).unwrap().name = "Receiver".into();
            h.reset(d, "Retopo");
            h.step();
            let end = Instant::now() + Duration::from_secs(180);
            while h.st.ref_busy() && Instant::now() < end {
                h.step();
                std::thread::sleep(Duration::from_millis(20));
            }
            h.settle();
            h.st.toast = None;
            let refm = h.st.reference.clone().expect("reference");
            let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
            let toast = |h: &Harness| h.st.toast.as_ref().map(|t| t.text.clone()).unwrap_or_default();
            let wait_dev = |h: &mut Harness| {
                let end = Instant::now() + Duration::from_secs(60);
                h.step();
                while h.st.dev_busy() && Instant::now() < end {
                    h.step();
                    std::thread::sleep(Duration::from_millis(10));
                }
                h.steps(2);
            };
            let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
            // 1. the receiver's back: side and top, a large blend between
            h.st.camera.yaw = 0.55;
            h.st.camera.pitch = 0.5;
            h.st.camera.frame(Vec3::new(-16.0, 90.0, 2.0), Vec3::new(2.0, 106.0, 16.0));
            h.steps(2);
            h.shot("zero-scan-fillet-1-block");
            h.st.set_deviation(true);
            wait_dev(&mut h);
            h.shot("zero-scan-fillet-2-dev-before");
            h.st.set_deviation(false);
            h.st.set_sel_mode(SelMode::Edge);
            h.st.select(None, false);
            h.st.edge_sel = vec![EdgeRef { faces: [tag(f, 2), tag(f, 4)], at: DVec3::new(-7.25, 101.3, 13.2) }];
            h.steps(3);
            h.settle();
            h.steps(12);
            h.shot("zero-scan-fillet-3-edge");
            h.st.fit_round_to_scan();
            h.settle();
            eprintln!("  receiver: {}", toast(&h));
            h.shot("zero-scan-fillet-4-fit");
            // the deviation with nothing selected (the arcs read are shown
            // while the fillet is)
            let fillet = h.st.selection.clone();
            h.st.select(None, false);
            h.st.set_deviation(true);
            wait_dev(&mut h);
            if let Some(d) = &h.st.deviation {
                eprintln!("  deviation after: {} near, {} within {} mm, median {:.3}, 95 % {:.3}", d.near, d.within, d.tol, d.p50, d.p95);
            }
            h.shot("zero-scan-fillet-5-dev-after");
            h.st.set_deviation(false);
            h.st.selection = fillet;
            h.st.ref_shown = false;
            h.steps(12);
            h.shot("zero-scan-fillet-6-alone");
            h.st.ref_shown = true;
            // 2. the square button: its block read as in step 5, then its
            // four straight top edges fitted
            h.st.set_sel_mode(SelMode::Object);
            h.st.select(None, false);
            h.st.toast = None;
            h.st.camera.yaw = 0.35;
            h.st.camera.pitch = 0.3;
            h.st.camera.frame(Vec3::new(-24.0, 68.0, 8.0), Vec3::new(-3.0, 88.0, 18.0));
            h.steps(2);
            h.st.tool = Tool::Create(PrimKind::Box);
            let (a, b) = (h.screen_of(side(-16.25, 75.25)), h.screen_of(side(-9.75, 81.25)));
            h.move_to(a);
            h.steps(2);
            h.drag(a, b, 10, false);
            h.steps(2);
            h.press(b, false);
            h.step();
            h.settle();
            eprintln!("  button: {}", toast(&h));
            let block = h.st.selection.first().copied().unwrap_or(0);
            h.st.tool = Tool::Select;
            h.st.set_sel_mode(SelMode::Edge);
            h.st.select(None, false);
            let top = tag(block, 1);
            let m = h.st.model.clone().expect("model");
            let flat = |t: i64| m.faces.iter().any(|x| x.tag.map(|g| g.pack()) == Some(t) && x.kind == nurbs_kernel::model::SurfKind::Plane);
            let picks: Vec<EdgeRef> = (0..m.edges.len())
                .filter_map(|i| {
                    let r = h.st.edge_ref(i)?;
                    let other = if r.faces[0] == top { r.faces[1] } else if r.faces[1] == top { r.faces[0] } else { return None };
                    flat(other).then_some(r)
                })
                .collect();
            eprintln!("  button: {} top edges picked", picks.len());
            h.st.edge_sel = picks;
            h.st.toast = None;
            h.st.camera.yaw = 0.45;
            h.st.camera.pitch = 0.55;
            h.st.camera.frame(Vec3::new(-19.0, 72.0, 11.0), Vec3::new(-7.0, 84.0, 18.0));
            h.steps(3);
            h.settle();
            h.steps(12);
            h.shot("zero-scan-fillet-7-button-edges");
            h.st.fit_round_to_scan();
            h.settle();
            eprintln!("  button edges: {}", toast(&h));
            h.shot("zero-scan-fillet-8-button-fit");
            h.st.ref_shown = false;
            h.steps(2);
            h.shot("zero-scan-fillet-9-button-alone");
            h.st.ref_shown = true;
            for f in &h.st.doc.features {
                eprintln!("  {} {:?} {:?} round {:?}", f.name, f.op, f.prim, f.round.as_ref().map(|r| (r.size, r.edges.len())));
            }
        }
    }

    if want("tension-point") {
        // the top front edge filleted at 2 mm, then the top -X edge at 3 mm:
        // OpenCascade carries the second round the first one's end and down
        // the front vertical edge, its corner there closing on a point of
        // the -X side; with tension that corner turns conic too
        let mut d = Doc::default();
        let bx = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Point corner");
        h.settle();
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut a = 0;
        h.st.edit("Fillet", |d| a = d.add_round(2.0, false, vec![EdgeRef { faces: [tag(bx, 2), tag(bx, 4)], at: DVec3::new(0.0, 20.0, 15.0) }]));
        h.settle();
        let mut b = 0;
        h.st.edit("Fillet", |d| b = d.add_round(3.0, false, vec![EdgeRef { faces: [tag(bx, 2), tag(bx, 1)], at: DVec3::new(-20.0, 20.0, 0.0) }]));
        h.settle();
        let _ = a;
        h.st.select(None, false);
        h.st.camera.yaw = -0.75;
        h.st.camera.pitch = 0.55;
        h.st.camera.frame(Vec3::new(-24.0, 6.0, 4.0), Vec3::new(-10.0, 22.0, 18.0));
        h.st.camera.target = Vec3::new(-18.5, 17.0, 13.0);
        h.st.camera.dist *= 0.45;
        h.steps(2);
        h.settle();
        h.shot("zero-tension-point-0-blended");
        // (Blend corners off: the shape tension is made on, still circular)
        h.st.edit("Blend", |d| d.feature_mut(b).unwrap().round.as_mut().unwrap().blend = false);
        h.settle();
        h.shot("zero-tension-point-1-circular");
        for (t, name) in [(0.7, "2-full"), (0.3, "3-flat")] {
            h.st.set_round_tension(b, t, true);
            h.st.end_live();
            h.settle();
            eprintln!("  tension {t}: errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
            h.shot(&format!("zero-tension-point-{name}"));
        }
    }
    if want("tension") {
        // the direct fillet's modifiers: Shift held during the drag sets
        // the tension (up fuller), Ctrl held makes a chamfer
        h.reset(test_part(), "Test part");
        h.key(egui::Key::Num3);
        let a = h.screen_of(Vec3::new(12.0, 20.0, 15.0));
        h.drag(a, a + egui::vec2(0.0, -60.0), 10, true);
        h.settle();
        let fillet = |h: &Harness| h.st.doc.features.iter().filter(|f| f.round.is_some()).map(|f| (f.name.clone(), f.round.as_ref().unwrap().size, f.round.as_ref().unwrap().tension, f.round.as_ref().unwrap().chamfer)).collect::<Vec<_>>();
        eprintln!("  fillet {:?}", fillet(&h));
        h.shot("zero-tension-1-circular");
        // on the fillet's face: Shift held, up = fuller
        let face = h.screen_of(Vec3::new(14.0, 19.3, 14.3));
        h.press(face, true);
        h.move_to(face + egui::vec2(0.0, -4.0));
        h.hold(Modifiers::SHIFT);
        for i in 1..=10 {
            h.move_to(face + egui::vec2(0.0, -4.0 - 6.0 * i as f32));
        }
        h.settle();
        h.shot("zero-tension-2-shift-drag");
        h.press(face + egui::vec2(0.0, -64.0), false);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  after Shift drag {:?} errors {:?}", fillet(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-tension-3-fuller");
        // down = flatter
        let face = h.screen_of(Vec3::new(14.0, 19.3, 14.3));
        h.press(face, true);
        h.move_to(face + egui::vec2(0.0, 4.0));
        h.hold(Modifiers::SHIFT);
        for i in 1..=10 {
            h.move_to(face + egui::vec2(0.0, 4.0 + 12.0 * i as f32));
        }
        h.press(face + egui::vec2(0.0, 124.0), false);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  flatter {:?}", fillet(&h));
        h.shot("zero-tension-4-flatter");
        // Ctrl held on another edge: a chamfer
        h.key(egui::Key::Escape);
        let b = h.screen_of(Vec3::new(20.0, 8.0, 15.0));
        h.press(b, true);
        h.move_to(b + egui::vec2(4.0, 0.0));
        h.hold(Modifiers::CTRL);
        for i in 1..=10 {
            h.move_to(b + egui::vec2(4.0 + 4.0 * i as f32, 0.0));
        }
        h.press(b + egui::vec2(44.0, 0.0), false);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  Ctrl drag {:?}", fillet(&h));
        h.shot("zero-tension-5-ctrl-chamfer");
        // a sketch corner: rounded, then Shift drag on it
        h.key(egui::Key::Num1);
        h.st.camera.frame(Vec3::new(-60.0, 0.0, 10.0), Vec3::new(20.0, 0.0, 50.0));
        h.steps(2);
        h.key(egui::Key::L);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        for (x, z) in [(-50.0, 20.0), (-20.0, 20.0), (-20.0, 45.0), (-50.0, 45.0), (-50.0, 20.0)] {
            h.click(g(&h, x, z));
        }
        h.click(g(&h, -30.0, 30.0) + egui::vec2(0.0, -40.0));
        h.settle();
        let sk = h.st.doc.features.iter().find(|f| f.profile.is_some() && !f.is_path()).map(|f| f.id);
        h.key(egui::Key::Num2);
        h.steps(2);
        if let Some(id) = sk {
            let top = h.st.doc.feature(id).map(|f| f.prim.height()).unwrap_or(0.0);
            if let Some(v) = h.st.corner_vertex(id, 1, top) {
                let s = h.screen_of(v.as_vec3());
                h.drag(s, s + egui::vec2(-20.0, 20.0), 10, true);
                h.settle();
                h.shot("zero-tension-6-corner-circular");
                if let Some(v) = h.st.vert_sel.first().copied() {
                    // Shift: the dot towards the sharp corner (fuller)
                    let s = h.screen_of(v.as_vec3());
                    let f = h.st.doc.feature(id).unwrap().clone();
                    let (Prim::Profile { x, z, .. }, Some(pr)) = (&f.prim, &f.profile) else { panic!() };
                    let c = pr.cuts(*x, *z)[1].unwrap();
                    let cw = f.matrix().transform_point3(DVec3::new(c.corner[0], top, c.corner[1]));
                    let k = h.screen_of(cw.as_vec3());
                    h.press(s, true);
                    h.move_to(s + (k - s) * 0.05);
                    h.hold(Modifiers::SHIFT);
                    for i in 1..=10 {
                        h.move_to(s + (k - s) * (0.05 + 0.055 * i as f32));
                    }
                    h.settle();
                    h.shot("zero-tension-7-corner-shift");
                    h.press(s + (k - s) * 0.6, false);
                    h.hold(Modifiers::NONE);
                    h.settle();
                }
                eprintln!("  corner {:?} tension {:?}", h.st.doc.feature(id).and_then(|f| f.profile.as_ref()).map(|p| p.corner.clone()), h.st.doc.feature(id).and_then(|f| f.profile.as_ref()).map(|p| p.tension.clone()));
                h.shot("zero-tension-8-corner-fuller");
            }
        }
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("knife-shift") {
        // Romain 25 nov.: "Pour le Knife ne pas activer de snaping, juste si
        // on maintient SHIFT … je pose un point, avec SHIFT je veux pouvoir
        // descendre poser un autre point aligné par rapport au premier".
        // A point on the block's top front edge, then the pointer on its
        // bottom front edge 14 points off the vertical: plain, where it is;
        // Shift, straight below the first (along Y); then near a corner:
        // plain, nothing catches; Shift, the corner
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Block");
        h.settle();
        h.key(egui::Key::S);
        let a = h.screen_of(Vec3::new(-6.0, 20.0, 15.0));
        h.move_to(a);
        h.steps(2);
        h.click(a);
        h.settle();
        let below = h.screen_of(Vec3::new(-6.0, 0.0, 15.0));
        let p = below + egui::vec2(14.0, 0.0);
        h.move_to(p);
        h.steps(2);
        eprintln!("  plain: {:?} guide {:?}", h.st.knife_hover, h.st.knife_guide.map(|g| g.what));
        h.shot("zero-knife-shift-1-plain");
        h.hold(Modifiers::SHIFT);
        h.steps(2);
        eprintln!("  Shift: {:?} guide {:?}", h.st.knife_hover, h.st.knife_guide.map(|g| g.what));
        h.shot("zero-knife-shift-2-aligned");
        h.click(p);
        h.settle();
        h.hold(Modifiers::NONE);
        let c = h.screen_of(Vec3::new(20.0, 20.0, 15.0)) + egui::vec2(-6.0, 5.0);
        h.move_to(c);
        h.steps(2);
        eprintln!("  near the corner, plain: {:?} caught {}", h.st.knife_hover, h.st.knife_hover_point);
        h.hold(Modifiers::SHIFT);
        h.steps(2);
        eprintln!("  near the corner, Shift: {:?} caught {}", h.st.knife_hover, h.st.knife_hover_point);
        h.shot("zero-knife-shift-3-corner");
        h.hold(Modifiers::NONE);
        h.key(egui::Key::Enter);
        h.settle();
        for f in h.st.doc.features.iter().filter(|f| f.cut.is_some()) {
            let k = f.cut.as_ref().unwrap();
            eprintln!("  {} points {:?} lines {:?}", f.name, k.pts.iter().map(|q| q.at).collect::<Vec<_>>(), k.segs);
        }
        eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-knife-shift-4-done");
    }

    if want("knife") {
        // from Forme Rectify: the Knife (K) across the block's top, from
        // the front edge's middle to the back edge's, then a point (J)
        h.reset(test_part(), "Test part");
        h.key(egui::Key::K);
        let a = h.screen_of(Vec3::new(-10.0, 20.0, 15.0));
        h.move_to(a);
        h.steps(2);
        eprintln!("  hover {:?}", h.st.knife_hover);
        h.click(a);
        h.settle();
        let b = h.screen_of(Vec3::new(-10.0, 20.0, -15.0));
        h.move_to(b);
        h.steps(2);
        h.shot("zero-knife-1-line");
        h.click(b);
        h.settle();
        h.key(egui::Key::Enter);
        h.settle();
        for f in h.st.doc.features.iter().filter(|f| f.cut.is_some()) {
            let k = f.cut.as_ref().unwrap();
            eprintln!("  {} {} points {:?} lines", f.name, k.pts.len(), k.segs);
        }
        eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-knife-2-done");
        h.key(egui::Key::J);
        let c = h.screen_of(Vec3::new(20.0, 8.0, 15.0));
        h.move_to(c);
        h.steps(2);
        h.click(c);
        h.settle();
        h.key(egui::Key::Escape);
        h.shot("zero-knife-3-point");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
        eprintln!("  edges {} errors {:?}", h.st.model.as_ref().map(|m| m.edges.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
    }

    if want("knife-corner") {
        // Romain's tab (20 nov. 6 h 45): the block's history marker back
        // (its fillet left out), a Knife from corner to corner across the
        // front face: one step, one line (each click made a Knife of its
        // own, and a corner's edge could miss the face)
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        let t = |sub: u16| FaceTag { feature: b, sub }.pack();
        d.add_round(3.0, false, vec![EdgeRef { faces: [t(2), t(5)], at: glam::DVec3::new(0.0, 20.0, -15.0) }]);
        h.reset(d, "Corner");
        h.settle();
        h.st.set_marker(b, 0);
        h.settle();
        h.key(egui::Key::S);
        for at in [Vec3::new(-20.0, 0.0, 15.0), Vec3::new(20.0, 20.0, 15.0)] {
            let p = h.screen_of(at);
            h.move_to(p);
            h.steps(2);
            // corners catch only with Shift held (25 nov.)
            h.hold(Modifiers::SHIFT);
            h.steps(1);
            eprintln!("  pick at {at:?}: {:?}", h.st.knife_pick([p.x, p.y], true).map(|k| (h.st.edge_ref(k.0).map(|r| r.faces), k.2, k.3)));
            h.click(p);
            h.settle();
            h.hold(Modifiers::NONE);
        }
        h.key(egui::Key::Enter);
        h.settle();
        for f in h.st.doc.features.iter().filter(|f| f.cut.is_some()) {
            let k = f.cut.as_ref().unwrap();
            eprintln!("  {} {} points {:?} lines, suspended {}", f.name, k.pts.len(), k.segs, f.suspended);
        }
        eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-knife-corner");
    }

    if want("knife-loop") {
        // loop cuts (19 nov., 23 h): Ctrl over the top back edge of a box
        // whose top front edge is filleted: the loop round it, across the
        // fillet; then a plain click: a cut across one face only
        let say = |h: &Harness| {
            for f in h.st.doc.features.iter().filter(|f| f.cut.is_some()) {
                let k = f.cut.as_ref().unwrap();
                eprintln!("  {} {} points {:?} lines", f.name, k.pts.len(), k.segs);
            }
            eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        };
        let mut d = Doc::default();
        let c = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let t = |sub: u16| FaceTag { feature: c, sub }.pack();
        d.add_round(5.0, false, vec![EdgeRef { faces: [t(2), t(4)], at: DVec3::new(0.0, 20.0, 15.0) }]);
        h.reset(d, "Filleted box");
        h.settle();
        say(&h);
        h.key(egui::Key::K);
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        let a = h.screen_of(Vec3::new(8.0, 20.0, -15.0));
        h.move_to(a);
        h.steps(2);
        eprintln!("  loop preview {:?}", h.st.knife_preview.as_ref().map(|(v, c)| (v.len(), *c)));
        h.shot("zero-knife-loop-1-preview");
        h.click(a);
        h.settle();
        h.hold(Modifiers::CTRL);
        say(&h);
        h.shot("zero-knife-loop-2-done");
        // Ctrl + click on the +X side's bottom edge: across that face
        let b = h.screen_of(Vec3::new(20.0, 0.6, -5.0));
        h.move_to(b);
        h.steps(2);
        eprintln!("  face preview {:?}", h.st.knife_preview.as_ref().map(|(v, c)| (v.clone(), *c)));
        h.shot("zero-knife-loop-3-face");
        h.click(b);
        h.settle();
        h.hold(Modifiers::NONE);
        say(&h);
        // the test part's front face (notched by the slot): square to its
        // bottom edge
        h.reset(test_part(), "Test part");
        h.key(egui::Key::S);
        h.hold(Modifiers::CTRL);
        let c2 = h.screen_of(Vec3::new(-15.0, 0.6, 15.0));
        h.move_to(c2);
        h.steps(2);
        eprintln!("  front preview {:?}", h.st.knife_preview.as_ref().map(|(v, c)| (v.clone(), *c)));
        h.click(c2);
        h.settle();
        say(&h);
        // Ctrl + Shift on the test part: the loop goes on across flat faces
        h.hold(Modifiers::CTRL | Modifiers::SHIFT);
        let d2 = h.screen_of(Vec3::new(15.0, 0.6, 15.0));
        h.move_to(d2);
        h.steps(2);
        eprintln!("  test part loop {:?}", h.st.knife_preview.as_ref().map(|(v, c)| (v.len(), *c)));
        h.shot("zero-knife-loop-4-front");
        h.click(d2);
        h.settle();
        h.hold(Modifiers::NONE);
        say(&h);
        h.shot("zero-knife-loop-5-front-loop");
        // X-ray (Alt + X)
        h.hold(Modifiers::ALT);
        h.key(egui::Key::X);
        h.hold(Modifiers::NONE);
        eprintln!("  xray {}", h.st.xray);
        h.shot("zero-knife-loop-6-xray");
        eprintln!("  undo steps: {:?}", h.st.undo_labels());
    }

    if want("comp-flow") {
        // Romain's flow (19 nov. 23 h 18): a cube, the marking menu to
        // Vertex mode, two vertices moved with W, the menu back to Object
        // mode, the cube scaled; then an edge and a face moved and scaled
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            let t = Instant::now();
            h.drag(grab, grab + by, 10, true);
            let live = t.elapsed();
            h.settle();
            eprintln!("  drag {:?}, built {:?}", live, t.elapsed());
        };
        let say = |h: &Harness, what: &str| {
            let steps: Vec<String> = h.st.doc.features.iter().map(|f| f.name.clone()).collect();
            eprintln!("  {what}: mode {:?} tool {:?} steps {:?} faces {} errors {:?}", h.st.sel_mode, h.st.tool, steps, h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        };
        let flick = |h: &mut Harness, at: Pos2, d: egui::Vec2| {
            h.rpress(at, true);
            h.move_to(at + d * 0.5);
            h.move_to(at + d);
            h.rpress(at + d, false);
            h.steps(3);
            h.settle();
        };
        h.reset(Doc::default(), "Untitled");
        h.hold(Modifiers::SHIFT);
        h.key(egui::Key::B);
        h.hold(Modifiers::NONE);
        h.settle();
        h.st.camera.frame(Vec3::new(-15.0, 0.0, -15.0), Vec3::new(15.0, 25.0, 15.0));
        h.steps(2);
        // (the shape's window took its place before the view was framed and
        // stays there, over the cube now: picked again, it is placed again)
        let sel = std::mem::take(&mut h.st.selection);
        h.steps(2);
        h.st.selection = sel;
        h.steps(2);
        say(&h, "cube");
        let mid = h.screen_of(Vec3::new(0.0, 10.0, 10.0));
        flick(&mut h, mid, vec2(-80.0, 0.0));
        say(&h, "menu west");
        h.click(h.screen_of(Vec3::new(-10.0, 20.0, 10.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(10.0, 20.0, 10.0)));
        h.hold(Modifiers::NONE);
        h.steps(2);
        eprintln!("  vertices picked {:?}", h.st.vert_sel);
        h.key(egui::Key::W);
        pull(&mut h, 1, 5.0);
        say(&h, "two vertices up 5");
        h.shot("zero-comp-flow-1-vertices");
        flick(&mut h, mid, vec2(57.0, -57.0));
        say(&h, "menu NE");
        h.key(egui::Key::R);
        let c = h.screen_of(h.st.pivot().expect("pivot").as_vec3());
        let t = Instant::now();
        h.drag(c, c + vec2(60.0, 0.0), 10, true);
        h.settle();
        eprintln!("  scale {:?} prim {:?}", t.elapsed(), h.st.doc.features[0].prim);
        say(&h, "scaled");
        h.shot("zero-comp-flow-2-scaled");
        // an edge: W then R
        h.st.undo_doc();
        h.settle();
        h.key(egui::Key::F10);
        h.click(h.screen_of(Vec3::new(0.0, 0.0, 10.0)));
        h.steps(2);
        eprintln!("  edges picked {}", h.st.edge_sel.len());
        h.key(egui::Key::W);
        pull(&mut h, 2, 4.0);
        say(&h, "edge out 4");
        h.st.select(None, false);
        h.key(egui::Key::Escape);
        // a face: W then R
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(10.0, 8.0, 0.0)));
        h.steps(2);
        eprintln!("  faces picked {}", h.st.face_sel.len());
        h.key(egui::Key::W);
        pull(&mut h, 0, 3.0);
        say(&h, "face +X 3");
        h.st.select(None, false);
        h.click(h.screen_of(Vec3::new(0.0, 8.0, 10.0)));
        h.key(egui::Key::R);
        h.steps(2);
        let c = h.screen_of(h.st.pivot().expect("pivot").as_vec3());
        h.drag(c, c - vec2(40.0, 0.0), 10, true);
        h.settle();
        say(&h, "face scaled");
        h.shot("zero-comp-flow-3-face");
        // Shift + drag on a picked face: extrude; two faces picked
        h.st.select(None, false);
        h.key(egui::Key::W);
        h.key(egui::Key::Escape);
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 10.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(10.0, 10.0, 0.0)));
        eprintln!("  faces picked {}", h.st.face_sel.len());
        let a = h.screen_of(Vec3::new(0.0, 10.0, 10.0));
        let b = h.screen_of(Vec3::new(0.0, 10.0, 16.0));
        h.drag(a, b, 10, true);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "shift drag on two faces");
        h.shot("zero-comp-flow-4-extrude");
        // a vertex fillet on a fresh cube: a drag from its corner
        h.reset(Doc::default(), "Untitled");
        h.hold(Modifiers::SHIFT);
        h.key(egui::Key::B);
        h.hold(Modifiers::NONE);
        h.settle();
        h.key(egui::Key::F9);
        h.key(egui::Key::Q);
        let v = h.screen_of(Vec3::new(10.0, 20.0, 10.0));
        h.move_to(v);
        h.steps(2);
        h.drag(v, v + vec2(0.0, -40.0), 10, true);
        h.settle();
        say(&h, "vertex fillet");
        eprintln!("  fillet edges {:?}", h.st.doc.features.iter().filter_map(|f| f.round.as_ref().map(|r| (r.size, r.edges.len()))).collect::<Vec<_>>());
        h.shot("zero-comp-flow-5-vertex-fillet");
        // the corner's faces picked, Ctrl + D: the cube and its fillet copied in place, moved
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 10.0)));
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        say(&h, "duplicated");
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Z) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let by = h.screen_of(c + Vec3::Z * 30.0) - s0;
        h.drag(grab, grab + by, 10, true);
        h.settle();
        say(&h, "copy moved");
        h.shot("zero-comp-flow-6-duplicate");
    }

    if want("slot-hand") {
        // the Slot by hand (20 nov.): a drag on the block's top along X,
        // the width moved, a click, the height moved down, a click (Carve)
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 60.0, y: 20.0, z: 40.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Block");
        h.st.camera.frame(Vec3::new(-30.0, 0.0, -20.0), Vec3::new(30.0, 20.0, 20.0));
        h.steps(2);
        h.settle();
        h.st.mode = Op::Carve;
        h.hold(Modifiers::SHIFT);
        h.key(egui::Key::S);
        h.hold(Modifiers::NONE);
        h.steps(2);
        let (a, b) = (h.screen_of(Vec3::new(-15.0, 20.0, 0.0)), h.screen_of(Vec3::new(15.0, 20.0, 0.0)));
        h.drag(a, b, 10, true);
        h.steps(2);
        let w = h.screen_of(Vec3::new(0.0, 20.0, 4.0));
        h.move_to(w);
        h.steps(2);
        eprintln!("  slot drawn: {:?}", h.st.slot_draw.as_ref().map(|s| (s.len(), s.w, s.width)));
        h.shot("zero-slot-hand-1-width");
        h.click(w);
        h.steps(2);
        let down = w + egui::vec2(0.0, 60.0);
        h.move_to(down);
        h.steps(2);
        h.click(down);
        h.settle();
        eprintln!("  slot made: steps {:?} faces {} errors {:?}", h.st.doc.features.iter().map(|f| (f.name.clone(), f.prim)).collect::<Vec<_>>(), h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-slot-hand-2-made");
        // Object mode: a click on the fillet selects the block, all lit
        h.key(egui::Key::Num1);
        h.click(h.screen_of(Vec3::new(20.0, 20.0, 0.0)));
        h.steps(2);
        eprintln!("  object click: selection {:?}", h.st.selection);
        h.shot("zero-slot-hand-3-object");
        // Shift held (Romain 20 nov., 9 h 27): a drag 6° off X drawn level
        h.key(egui::Key::Escape);
        h.hold(Modifiers::SHIFT);
        h.key(egui::Key::S);
        h.steps(2);
        let (a, b) = (h.screen_of(Vec3::new(-20.0, 20.0, -12.0)), h.screen_of(Vec3::new(10.0, 20.0, -9.0)));
        h.drag(a, b, 10, true);
        h.hold(Modifiers::NONE);
        h.steps(2);
        eprintln!("  shift slot: {:?}", h.st.slot_draw.as_ref().map(|s| (s.a, s.b)));
        h.shot("zero-slot-hand-4-shift");
        h.key(egui::Key::Escape);
    }

    if want("dup-faces") {
        // Ctrl + D on faces (20 nov.): a block's faces all but its bottom
        // picked by a rectangle in X-ray, copied as a piece (closed by a
        // bottom) and moved 50 along X; then the top alone (a sheet)
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Block");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(75.0, 25.0, 20.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::F11);
        h.st.xray = true;
        let (a, b) = (h.screen_of(Vec3::new(-22.0, 22.0, 0.0)), h.screen_of(Vec3::new(22.0, 5.0, 0.0)));
        h.drag(egui::pos2(a.x.min(b.x) - 60.0, a.y.min(b.y) - 60.0), egui::pos2(a.x.max(b.x) + 60.0, a.y.max(b.y)), 10, true);
        h.steps(2);
        eprintln!("  faces picked {}", h.st.face_sel.len());
        h.st.xray = false;
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::X) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let by = h.screen_of(c + Vec3::X * 50.0) - s0;
        h.drag(grab, grab + by, 10, true);
        h.settle();
        eprintln!("  tweak {:?}", h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| (t.delta, t.copy)));
        eprintln!("  copy moved: steps {:?} faces {} errors {:?}", h.st.doc.features.iter().map(|f| f.name.clone()).collect::<Vec<_>>(), h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-dup-faces-1-piece");
        // a double-click on the copy's top (20 nov.): its piece's faces,
        // then moved up 10 as one
        h.key(egui::Key::F11);
        h.key(egui::Key::Escape);
        let p = h.screen_of(Vec3::new(50.0, 20.0, 0.0));
        h.click(p);
        h.click(p);
        h.steps(2);
        eprintln!("  double-click: faces picked {} ({:?})", h.st.face_sel.len(), h.st.picked_faces());
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Y) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let by = h.screen_of(c + Vec3::Y * 10.0) - s0;
        h.drag(grab, grab + by, 10, true);
        h.settle();
        eprintln!("  tweak {:?}", h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| (t.delta, t.copy)));
        if let Some(m) = &h.st.model {
            let ys: Vec<f32> = m.positions.iter().filter(|q| q[0] > 30.0).map(|q| q[1]).collect();
            eprintln!("  the copy's y: {:?} to {:?}", ys.iter().cloned().fold(f32::MAX, f32::min), ys.iter().cloned().fold(f32::MIN, f32::max));
        }
        eprintln!("  piece moved: steps {:?} errors {:?}", h.st.doc.features.iter().map(|f| f.name.clone()).collect::<Vec<_>>(), h.st.model.as_ref().map(|m| m.errors.clone()));
        eprintln!("  journal: {:?}", h.st.journal.iter().rev().take(4).map(|j| format!("{} {}", j.kind, j.what)).collect::<Vec<_>>());
        h.shot("zero-dup-faces-2-linked");
        // an edge's loop: the copy's top front edge double-clicked
        h.key(egui::Key::F10);
        let p = h.screen_of(Vec3::new(50.0, 30.0, 15.0));
        h.click(p);
        h.click(p);
        h.steps(2);
        eprintln!("  edge double-click: {} edges", h.st.edge_sel.len());
    }

    if want("linked") {
        // double-clicks (20 nov.): a block whose four vertical edges are
        // filleted, its top's edges double-clicked (the loop round it)
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        let t = |sub: u16| FaceTag { feature: b, sub }.pack();
        let e = |a: u16, c: u16, x: f64, z: f64| EdgeRef { faces: [t(a), t(c)], at: glam::DVec3::new(x, 10.0, z) };
        d.add_round(5.0, false, vec![e(0, 4, 20.0, 15.0), e(0, 5, 20.0, -15.0), e(1, 4, -20.0, 15.0), e(1, 5, -20.0, -15.0)]);
        h.reset(d, "Rounded");
        h.settle();
        h.key(egui::Key::F10);
        let p = h.screen_of(Vec3::new(0.0, 20.0, 15.0));
        h.click(p);
        h.click(p);
        h.steps(2);
        eprintln!("  top edge double-clicked: {} edges", h.st.edge_sel.len());
        h.shot("zero-linked-1-edges");
        h.key(egui::Key::F11);
        h.steps(40);
        h.click(p + egui::vec2(0.0, 30.0));
        h.click(p + egui::vec2(0.0, 30.0));
        h.steps(2);
        eprintln!("  front face double-clicked: {} faces", h.st.face_sel.len());
        h.shot("zero-linked-2-faces");
        h.key(egui::Key::F9);
        h.steps(40);
        let q = h.screen_of(Vec3::new(-20.0, 20.0, 10.0));
        let v = h.st.pick_vertex([q.x, q.y]);
        if let Some(v) = v {
            let q = h.screen_of(v.as_vec3());
            h.click(q);
            h.click(q);
            h.steps(2);
        }
        eprintln!("  vertex {v:?} double-clicked: {} vertices", h.st.vert_sel.len());
    }

    if want("dup-move") {
        // Romain's steps (20 nov. 6 h 57): a cube, three faces picked,
        // duplicated, the copy moved, deselected, then one face of the copy
        // moved, then one of its edges
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(75.0, 25.0, 20.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::NONE);
        eprintln!("  picked {}", h.st.face_sel.len());
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        let arrow = |h: &mut Harness, axis: Vec3, by: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + axis) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let to = h.screen_of(c + axis * by) - s0;
            h.drag(grab, grab + to, 10, true);
            h.settle();
        };
        arrow(&mut h, Vec3::X, 50.0);
        eprintln!("  copy moved: {:?} errors {:?}", h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| t.delta), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.key(egui::Key::Escape);
        h.steps(30);
        // the copy's top
        h.click(h.screen_of(Vec3::new(50.0, 20.0, 0.0)));
        eprintln!("  picked {:?}", h.st.face_sel.iter().map(|r| r.tag).collect::<Vec<_>>());
        arrow(&mut h, Vec3::Y, 6.0);
        eprintln!("  face moved: {:?} {:?} errors {:?} toast {:?}", h.st.doc.features.last().map(|f| f.name.clone()), h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| t.delta), h.st.model.as_ref().map(|m| m.errors.clone()), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-dup-move-1-face");
        // an edge of the copy: its top front one
        h.key(egui::Key::F10);
        h.key(egui::Key::Escape);
        h.steps(30);
        h.click(h.screen_of(Vec3::new(50.0, 26.0, 15.0)));
        eprintln!("  edges picked {:?}", h.st.edge_sel.iter().map(|e| e.faces).collect::<Vec<_>>());
        arrow(&mut h, Vec3::Z, 5.0);
        eprintln!("  edge moved: {:?} {:?} errors {:?} toast {:?}", h.st.doc.features.last().map(|f| f.name.clone()), h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| t.delta), h.st.model.as_ref().map(|m| m.errors.clone()), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-dup-move-2-edge");
    }

    if want("dup-object") {
        // Romain (20 nov. 9 h 24): "CTRL + D doit dupliquer sur place et pas
        // à côté": in Object mode too, the copy in place, the move gizmo on
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(75.0, 25.0, 20.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::F8);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        let o = |h: &Harness, id| h.st.doc.feature(id).map(|f| f.origin);
        let copy = *h.st.selection.first().expect("the copy selected");
        eprintln!("  original {:?} copy {:?} gizmo {:?} toast {:?}", o(&h, b), o(&h, copy), h.st.gizmo, h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-dup-object-1-in-place");
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::X) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let to = h.screen_of(c + Vec3::X * 50.0) - s0;
        h.drag(grab, grab + to, 10, true);
        h.settle();
        eprintln!("  original {:?} copy {:?}", o(&h, b), o(&h, copy));
        h.shot("zero-dup-object-2-moved");
    }

    if want("move-free") {
        // the Move gizmo's centre (Romain 20 nov., 9 h 34, Maya): on all
        // three axes, in the plane facing the eye; on a point of interest
        // the block's corner lands on it in depth too
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        let b = d.add(Op::Add, Prim::Box { x: 10.0, y: 10.0, z: 10.0 }, glam::DVec3::new(60.0, 0.0, 20.0), glam::DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(80.0, 25.0, 30.0));
        h.steps(2);
        h.settle();
        h.click(h.screen_of(Vec3::new(60.0, 10.0, 20.0)));
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        h.move_to(s0);
        h.steps(2);
        eprintln!("  hot {:?}", h.st.hot_handle);
        // up and left on screen: free, off the axes
        h.drag(s0, s0 + vec2(-120.0, -60.0), 10, false);
        h.steps(3);
        eprintln!("  free: block at {:?}", h.st.doc.feature(b).map(|f| f.origin));
        h.shot("zero-move-free-1-drag");
        h.press(s0 + vec2(-120.0, -60.0), false);
        h.settle();
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        // onto the big block's top corner (20, 20, 15): the pointer there
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let to = h.screen_of(Vec3::new(20.0, 20.0, 15.0));
        h.drag(s0, to, 12, false);
        h.steps(3);
        eprintln!("  snapped {:?}", h.st.snap_shown.as_ref().map(|s| (s.kind, s.pos)));
        h.shot("zero-move-free-2-snap");
        h.press(to, false);
        h.settle();
        eprintln!("  on the corner: block at {:?}", h.st.doc.feature(b).map(|f| f.origin));
        h.shot("zero-move-free-3-made");
    }

    if want("undo-select") {
        // Ctrl + Z through the clicks (Romain 20 nov., 9 h 38): three faces
        // picked one by one, three Ctrl + Z take them off one by one; then a
        // move undone gives back its selection
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(25.0, 25.0, 20.0));
        h.steps(2);
        h.settle();
        let z = |h: &mut Harness| {
            h.hold(Modifiers::CTRL);
            h.key(egui::Key::Z);
            h.hold(Modifiers::NONE);
            h.steps(2);
        };
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::NONE);
        h.steps(2);
        eprintln!("  picked {} · undo {:?}", h.st.face_sel.len(), h.st.undo.iter().map(|u| u.label.clone()).collect::<Vec<_>>());
        for _ in 0..4 {
            z(&mut h);
            eprintln!("  Ctrl + Z: faces {} mode {:?} toast {:?}", h.st.face_sel.len(), h.st.sel_mode, h.st.toast.as_ref().map(|t| t.text.clone()));
        }
        for _ in 0..2 {
            h.hold(Modifiers::CTRL);
            h.key(egui::Key::Y);
            h.hold(Modifiers::NONE);
            h.steps(2);
            eprintln!("  Ctrl + Y: faces {} mode {:?}", h.st.face_sel.len(), h.st.sel_mode);
        }
        h.shot("zero-undo-select-1-redo");
        // the three faces moved up, the move undone: the move gone, the
        // three faces still picked
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::NONE);
        h.steps(2);
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Y) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let to = h.screen_of(c + Vec3::Y * 5.0) - s0;
        h.drag(grab, grab + to, 10, true);
        h.settle();
        eprintln!("  moved: steps {} faces picked {}", h.st.doc.features.len(), h.st.face_sel.len());
        z(&mut h);
        h.settle();
        eprintln!("  move undone: steps {} faces picked {} selection {:?}", h.st.doc.features.len(), h.st.face_sel.len(), h.st.selection);
        h.shot("zero-undo-select-2-move-undone");
    }

    if want("corner4") {
        // Romain 20 nov., 9 h 56: a cap standing flush on a pocket's end
        // (extrudes there and back): four edges at one corner. The top cut
        // across first (his Loop cut), so the pocket's rim comes in two
        // pieces: its piece by the corner picked is drawn picked (it was
        // drawn on its other piece); the four edges filleted in one step,
        // also after the cap's top edge was rounded
        let tg = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut d = Doc::default();
        let a = d.add(Op::Add, Prim::Box { x: 40.0, y: 10.0, z: 20.0 }, glam::DVec3::new(15.0, 0.0, 0.0), DQuat::IDENTITY);
        let front = EdgeRef { faces: [tg(a, 2), tg(a, 5)], at: glam::DVec3::new(15.0, 10.0, -10.0) };
        let back = EdgeRef { faces: [tg(a, 2), tg(a, 4)], at: glam::DVec3::new(15.0, 10.0, 10.0) };
        d.add_knife(
            nurbs_kernel::doc::Knife {
                pts: vec![
                    nurbs_kernel::doc::KnifePoint { edge: front, f: 0.4375, at: glam::DVec3::new(17.5, 10.0, -10.0) },
                    nurbs_kernel::doc::KnifePoint { edge: back, f: 0.4375, at: glam::DVec3::new(17.5, 10.0, 10.0) },
                ],
                segs: vec![[0, 1]],
                remove_faces: vec![],
                remove_edges: vec![],
                fill: vec![],
            },
            "Knife",
        );
        let c = d.add(Op::Add, Prim::Cylinder { radius: 2.0, height: 10.0 }, glam::DVec3::new(30.0, 10.0, 0.0), DQuat::IDENTITY);
        let k = d.add(Op::Carve, Prim::Box { x: 25.0, y: 18.0, z: 4.0 }, glam::DVec3::new(17.5, 7.0, 0.0), DQuat::IDENTITY);
        let top = EdgeRef { faces: [tg(k, 0), tg(c, 1)], at: glam::DVec3::new(30.0, 20.0, 0.0) };
        let mut d2 = d.clone();
        d2.add_round(0.9, false, vec![top]);
        for (n, doc) in [("", d), ("-after-top", d2)] {
            h.reset(doc, "Corner");
            let look = |h: &mut Harness, yaw: f32| {
                h.st.camera.frame(Vec3::new(20.0, 6.0, -6.0), Vec3::new(34.0, 21.0, 2.0));
                h.st.camera.yaw = yaw;
                h.st.camera.pitch = 0.6;
                h.steps(2);
            };
            look(&mut h, -1.3);
            h.settle();
            h.key(egui::Key::F10);
            h.steps(1);
            // seen from the pocket: the rim's piece by the corner, the
            // corner's upright edges; from the other side: the cap's foot
            let pts = [(Vec3::new(24.0, 10.0, -2.0), -1.3), (Vec3::new(30.0, 15.0, -2.0), -1.3), (Vec3::new(30.0, 8.5, -2.0), -1.3), (Vec3::new(31.414, 10.0, -1.414), 2.0)];
            for (i, (p, yaw)) in pts.iter().enumerate() {
                if h.st.camera.yaw != *yaw {
                    look(&mut h, *yaw);
                }
                h.hold(if i == 0 { Modifiers::NONE } else { Modifiers::SHIFT });
                h.click(h.screen_of(*p));
                h.hold(Modifiers::NONE);
                h.steps(1);
            }
            look(&mut h, -1.3);
            let m = h.st.model.as_ref().unwrap();
            let drawn: Vec<String> = h.st.edge_sel.iter().filter_map(|r| h.st.model_edge_of(r)).map(|i| {
                let e = &m.edges[i];
                format!("{:.1},{:.1},{:.1} → {:.1},{:.1},{:.1}", e.pts[0][0], e.pts[0][1], e.pts[0][2], e.pts.last().unwrap()[0], e.pts.last().unwrap()[1], e.pts.last().unwrap()[2])
            }).collect();
            eprintln!("  picked {}: drawn on {:?}", h.st.edge_sel.len(), drawn);
            h.shot(&format!("zero-corner4{n}-1-picked"));
            h.st.set_round(0.5, false, true);
            h.st.end_live();
            h.settle();
            let m = h.st.model.as_ref().unwrap();
            eprintln!("  fillet: errors {:?} limits {:?} faces {}", m.errors, m.limits, m.faces.len());
            h.key(egui::Key::Escape);
            h.steps(2);
            h.shot(&format!("zero-corner4{n}-2-filleted"));
            look(&mut h, 2.0);
            h.shot(&format!("zero-corner4{n}-3-filleted-cap-side"));
        }
    }

    if want("carve-order") {
        // a Carve over a shape made after it (Romain 20 nov., 10 h 47: a
        // Sketch made first, a Pill after it, the Sketch set to Carve cut
        // nothing): set to Carve, it goes last and cuts; a Carve made first
        // beside, a block after it, the Carve moved onto it: likewise; a
        // boss standing in a pocket made before it, the pocket moved: kept
        let mut d = Doc::default();
        let a = d.add(Op::Add, Prim::Box { x: 40.0, y: 12.0, z: 12.0 }, DVec3::new(0.0, 14.0, 4.0), DQuat::IDENTITY);
        d.add(Op::Add, Prim::Box { x: 50.0, y: 20.0, z: 16.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let c = d.add(Op::Carve, Prim::Box { x: 10.0, y: 30.0, z: 10.0 }, DVec3::new(0.0, -5.0, 40.0), DQuat::IDENTITY);
        let e = d.add(Op::Add, Prim::Box { x: 30.0, y: 10.0, z: 20.0 }, DVec3::new(0.0, 0.0, -30.0), DQuat::IDENTITY);
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::new(70.0, 0.0, 0.0), DQuat::IDENTITY);
        let pocket = d.add(Op::Carve, Prim::Box { x: 16.0, y: 7.0, z: 12.0 }, DVec3::new(70.0, 14.0, 0.0), DQuat::IDENTITY);
        d.add(Op::Add, Prim::Box { x: 4.0, y: 4.0, z: 4.0 }, DVec3::new(70.0, 14.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Carves");
        h.st.camera.frame(Vec3::new(-30.0, -5.0, -45.0), Vec3::new(95.0, 30.0, 50.0));
        h.st.camera.dist *= 1.3;
        h.steps(2);
        h.settle();
        let order = |h: &Harness| h.st.doc.features.iter().map(|f| f.name.clone()).collect::<Vec<_>>().join(", ");
        let faces = |h: &Harness| h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0);
        eprintln!("  before: {} · faces {}", order(&h), faces(&h));
        h.shot("zero-carve-order-1-before");
        h.st.selection = vec![a];
        h.st.set_ops(&[a], Op::Carve);
        h.settle();
        eprintln!("  {a} set to Carve: {} · faces {} · toast {:?}", order(&h), faces(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-carve-order-2-set");
        // the Carve made first, moved onto the block made after it
        h.st.selection = vec![c];
        h.steps(2);
        // the gizmo's Z arrow dragged 70 mm towards the block (the drag
        // itself: begin, the shape moved live, end)
        let at = h.screen_of(h.st.pivot().unwrap().as_vec3());
        h.st.begin_drag(nurbs_app::state::Handle::Axis(2), [at.x, at.y]);
        h.st.live(|d| d.feature_mut(c).unwrap().origin.z -= 70.0);
        h.st.end_drag();
        h.settle();
        eprintln!("  {c} moved: {} · faces {} · toast {:?} · origin {:?}", order(&h), faces(&h), h.st.toast.as_ref().map(|t| t.text.clone()), h.st.doc.feature(c).map(|f| f.origin));
        h.shot("zero-carve-order-3-moved");
        let _ = e;
        // the pocket moved: the boss made in it after it stays
        h.st.selection = vec![pocket];
        h.steps(2);
        let at = h.screen_of(h.st.pivot().unwrap().as_vec3());
        h.st.begin_drag(nurbs_app::state::Handle::Axis(0), [at.x, at.y]);
        h.st.live(|d| d.feature_mut(pocket).unwrap().origin.x += 3.0);
        h.st.end_drag();
        h.settle();
        eprintln!("  pocket {pocket} moved: {} · faces {} · toast {:?}", order(&h), faces(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-carve-order-4-pocket");
        h.st.undo_doc();
        h.st.undo_doc();
        h.settle();
        eprintln!("  undo ×2: {} · faces {}", order(&h), faces(&h));
    }

    if want("only-selected") {
        // Only Selected (Romain 20 nov., 10 h 54): the pill's top straight
        // edge picked, filleted alone (it ends square where the edge
        // ends), then chamfered; off, the whole tangent outline
        let mut d = Doc::default();
        let p = d.add(Op::Add, Prim::Profile { x: 60.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(p).unwrap().profile = Some(nurbs_kernel::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], smooth: vec![false; 4], corner: vec![10.0; 4], tension: vec![], open: false, spline: false });
        h.reset(d, "Pill");
        h.st.camera.frame(Vec3::new(-32.0, 0.0, -12.0), Vec3::new(32.0, 22.0, 12.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(-5.0, 20.0, 10.0)));
        eprintln!("  picked {}", h.st.edge_sel.len());
        h.st.set_round_only(true);
        h.steps(2);
        h.shot("zero-only-1-picked");
        h.st.set_round(2.0, false, true);
        h.st.end_live();
        h.settle();
        let its = |h: &Harness| h.st.model.as_ref().map(|m| m.faces.iter().filter(|f| f.tag.map_or(false, |t| t.feature > p)).count()).unwrap_or(0);
        eprintln!("  fillet only: its faces {} errors {:?}", its(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-only-2-fillet");
        h.st.set_round(2.0, true, true);
        h.st.end_live();
        h.settle();
        eprintln!("  chamfer only: its faces {} errors {:?}", its(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-only-3-chamfer");
        h.st.set_round_only(false);
        h.settle();
        eprintln!("  chamfer, tangent edges: its faces {} errors {:?}", its(&h), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-only-4-off");
    }

    if want("preview-mirror") {
        // 21 nov.: whole shapes dragged show at once where they go even
        // with a Mirror in the scene: a block with a filleted edge on the +X
        // side, a Mirror across X, a block across the plane. The block and
        // its image as the app draws them at once (before the kernel's
        // answer), against the kernel's model of the same document.
        let mut d = Doc::default();
        let a = d.add(Op::Add, Prim::Box { x: 20.0, y: 12.0, z: 20.0 }, DVec3::new(40.0, 0.0, 0.0), DQuat::IDENTITY);
        let mid = d.add(Op::Add, Prim::Box { x: 30.0, y: 6.0, z: 30.0 }, DVec3::new(0.0, 0.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Preview");
        h.settle();
        let e = h.st.model.as_ref().and_then(|m| m.edges.iter().position(|e| e.pts.iter().all(|p| (p[1] - 12.0).abs() < 1e-3 && (p[2] - 10.0).abs() < 1e-3))).and_then(|i| h.st.edge_ref(i));
        if let Some(e) = e {
            h.st.sel_mode = SelMode::Edge;
            h.st.edge_sel = vec![e];
            h.st.set_round(3.0, false, true);
            h.settle();
            h.key(egui::Key::Num1);
            h.key(egui::Key::Escape);
        }
        h.st.selection.clear();
        h.hold(Modifiers::ALT);
        h.key(egui::Key::M);
        h.hold(Modifiers::NONE);
        h.settle();
        h.key(egui::Key::Escape);
        h.st.frame_all();
        h.settle();
        // the boxes of an element's faces on each side of the plane
        let boxes = |m: &nurbs_kernel::Model, fm: &[Option<glam::Mat4>], st: &AppState, el: u32| {
            let mut b = [[f32::MAX, f32::MIN, f32::MAX, f32::MIN, f32::MAX, f32::MIN]; 2];
            for (t, tri) in m.triangles.iter().enumerate() {
                let f = m.tri_face[t] as usize;
                if m.faces[f].tag.map(|t| st.element_of(t.feature)) != Some(el) {
                    continue;
                }
                for &v in tri {
                    let mut p = Vec3::from(m.positions[v as usize]);
                    if let Some(Some(x)) = fm.get(f) {
                        p = x.transform_point3(p);
                    }
                    let s = (p.x < 0.0) as usize;
                    for a in 0..3 {
                        b[s][2 * a] = b[s][2 * a].min(p[a]);
                        b[s][2 * a + 1] = b[s][2 * a + 1].max(p[a]);
                    }
                }
            }
            b
        };
        for (id, name) in [(a, "the block on one side"), (mid, "the block across the plane")] {
            h.st.selection = vec![id];
            h.key(egui::Key::W);
            h.settle();
            let pivot = h.st.pivot().unwrap().as_vec3();
            let v = h.st.view();
            let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
            let (p0, p1) = (h.screen_of(pivot + Vec3::X * k * 0.8), h.screen_of(pivot + Vec3::X * k * 1.6));
            h.move_to(p0);
            h.steps(2);
            h.press(p0, true);
            // (the pointer moved in one frame: the kernel has not answered)
            h.pending.push(Event::PointerMoved(p1));
            h.step();
            let m = h.st.model.clone().unwrap();
            let pv = h.st.drag_preview();
            let fm = pv.as_ref().map(|pv| nurbs_app::draw::preview_faces(&h.st, &m, pv)).unwrap_or_default();
            let shown = boxes(&m, &fm, &h.st, id);
            eprintln!("  {name}: handle {:?}, moved to x {:.2}, preview {} (faces moved {})", h.st.hot_handle, h.st.doc.feature(id).unwrap().origin.x, pv.is_some(), fm.iter().flatten().count());
            if id == a {
                h.shot("zero-preview-mirror-1-at-once");
            }
            h.settle();
            let m2 = h.st.model.clone().unwrap();
            let real = boxes(&m2, &[], &h.st, id);
            let same = (0..2).all(|s| (0..6).all(|i| (shown[s][i] - real[s][i]).abs() < 2e-3));
            eprintln!("    as drawn at once  +X {:?}  −X {:?}", shown[0], shown[1]);
            eprintln!("    the kernel's      +X {:?}  −X {:?}  (the same: {same})", real[0], real[1]);
            if id == a {
                h.shot("zero-preview-mirror-2-kernel");
            }
            h.press(p1, false);
            h.settle();
            h.st.undo();
            h.settle();
        }
    }

    if want("perf") {
        // FORME_DOC = a scene, FORME_DRAG = ids ("157,132"; else its last
        // shape): each selected and dragged along X by the move gizmo's
        // arrow for 60 frames at 60 a second; per frame the time of the
        // tick, of the interface and of the drawing (a software GPU here:
        // the drawing says little), how many answers the kernel gave
        // meanwhile and how long the last took; then the fine model
        if let Ok(p) = std::env::var("FORME_DOC") {
            let d = Doc::from_json(&std::fs::read_to_string(p).unwrap()).unwrap();
            // FORME_IPAD=1: as the iPad runs it (Studio, touch, manual tools,
            // History off); FORME_SMALL=1: a small picture, so the software
            // GPU weighs little against the work on the processor
            if std::env::var_os("FORME_SMALL").is_some() {
                h.size = [1112.0, 834.0];
                h.ppp = 1.0;
            }
            let t0 = Instant::now();
            h.reset(d, "Scene");
            if std::env::var_os("FORME_IPAD").is_some() {
                h.st.touch.on = true;
                h.st.manual_only = true;
                h.st.settings.studio = true;
                h.st.settings.history_off = true;
                h.st.settings.live_drag = std::env::var_os("FORME_LIVE").is_some();
                h.steps(3);
            }
            let m = h.st.model.clone();
            eprintln!("  loaded and built in {:.2} s: {} faces, {} triangles, {} edges, {} errors", t0.elapsed().as_secs_f64(), m.as_ref().map_or(0, |m| m.faces.len()), m.as_ref().map_or(0, |m| m.triangles.len()), m.as_ref().map_or(0, |m| m.edges.len()), m.as_ref().map_or(0, |m| m.errors.len()));
            let last = h.st.doc.features.iter().rev().find(|f| f.is_solid()).map(|f| f.id).unwrap_or(1);
            let ids: Vec<u32> = std::env::var("FORME_DRAG").ok().map(|v| v.split(',').filter_map(|w| w.parse().ok()).collect()).unwrap_or_else(|| vec![last]);
            let stats = |v: &[f64]| {
                let mut s = v.to_vec();
                s.sort_by(|a, b| a.total_cmp(b));
                (s.iter().sum::<f64>() / s.len().max(1) as f64, s[s.len() / 2], *s.last().unwrap_or(&0.0))
            };
            for id in ids {
                h.key(egui::Key::Escape);
                h.key(egui::Key::Num1);
                h.st.selection = vec![id];
                h.key(egui::Key::W);
                h.key(egui::Key::F);
                h.settle();
                let name = h.st.doc.feature(id).map(|f| f.name.clone()).unwrap_or_default();
                // at rest
                let rest: Vec<[f64; 3]> = (0..10).map(|_| h.frame_timed()).collect();
                let Some(pivot) = h.st.pivot() else {
                    eprintln!("  {id} {name}: no pivot");
                    continue;
                };
                let pivot = pivot.as_vec3();
                let v = h.st.view();
                let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
                let (a, b) = (h.screen_of(pivot + Vec3::X * k * 0.8), h.screen_of(pivot + Vec3::X * k * 1.8));
                h.move_to(a);
                h.steps(2);
                let hot = h.st.hot_handle;
                h.press(a, true);
                let gen0 = h.st.model_gen;
                let mut frames: Vec<[f64; 3]> = vec![];
                let mut answers: Vec<f64> = vec![];
                let mut seen = gen0;
                let n = 60;
                let t0 = Instant::now();
                for i in 1..=n {
                    let f0 = Instant::now();
                    h.pending.push(Event::PointerMoved(a + (b - a) * (i as f32 / n as f32)));
                    frames.push(h.frame_timed());
                    // FORME_SHOTS: pictures during the drag
                    if std::env::var_os("FORME_SHOTS").is_some() && (i == 12 || i == 40) {
                        h.shot(&format!("zero-perf-{id}-drag-{i}"));
                    }
                    if h.st.model_gen != seen {
                        seen = h.st.model_gen;
                        answers.push(h.st.round_ms as f64);
                    }
                    // 60 frames a second at most (the kernel works meanwhile)
                    if let Some(left) = Duration::from_millis(16).checked_sub(f0.elapsed()) {
                        std::thread::sleep(left);
                    }
                }
                let took = t0.elapsed().as_secs_f64();
                h.press(b, false);
                let t1 = Instant::now();
                h.settle();
                let fine = t1.elapsed().as_secs_f64();
                let col = |v: &[[f64; 3]], c: usize| stats(&v.iter().map(|f| f[c]).collect::<Vec<_>>());
                let (tk, ui, dr) = (col(&frames, 0), col(&frames, 1), col(&frames, 2));
                let (rt, ru, rd) = (col(&rest, 0), col(&rest, 1), col(&rest, 2));
                eprintln!("  {id} {name} (handle {hot:?}): {n} frames in {took:.2} s ({:.0} a second)", n as f64 / took);
                eprintln!("    at rest   tick {:.1} ms, interface {:.1}, drawing {:.1} (medians)", rt.1, ru.1, rd.1);
                eprintln!("    dragging  tick {:.1} / {:.1} max, interface {:.1} / {:.1} max ({} frames over 8 ms), drawing {:.1} / {:.1} max", tk.1, tk.2, ui.1, ui.2, frames.iter().filter(|f| f[0] + f[1] > 8.0).count(), dr.1, dr.2);
                eprintln!("    kernel    {} answers during the drag ({:.1} a second), each {:?} ms; fine model {:.2} s after the release", answers.len(), answers.len() as f64 / took, answers.iter().map(|a| a.round() as i64).collect::<Vec<_>>(), fine);
                eprintln!("    errors {:?}", h.st.model.as_ref().map(|m| m.errors.len()));
                if std::env::var_os("FORME_SHOTS").is_some() {
                    eprintln!("    after the release: {:?} · toast {:?}", h.st.model.as_ref().map(|m| m.errors.clone()), h.st.toast.as_ref().map(|t| t.text.clone()));
                    h.shot(&format!("zero-perf-{id}-released"));
                }
                h.st.undo();
                h.settle();
            }
        }
    }

    if want("object") {
        object(&mut h);
    }

    if want("gear") {
        gear(&mut h);
    }

    if want("gun") {
        gun(&mut h);
    }
    if want("user") {
        user(&mut h);
    }

    if want("library") {
        library(&mut h, &out);
    }

    if want("cable") {
        cable(&mut h);
    }

    if want("bridge-curved") {
        bridge_curved(&mut h);
    }

    if want("cable-edit") {
        cable_edit(&mut h);
    }

    if want("nested-groups") {
        nested_groups(&mut h);
    }

    if want("heavy") {
        // FORME_DOC = a scene: the tools tried on it as it is (nothing kept),
        // each frame's tick + interface time in ms (the drawing is left out:
        // a software GPU here). Hover and rectangle in each mode, X-ray, the
        // Knife and the Cube over the part, a click, a double-click, Isolate,
        // hide, delete, undo.
        if let Ok(p) = std::env::var("FORME_DOC") {
            let d = Doc::from_json(&std::fs::read_to_string(p).unwrap()).unwrap();
            h.reset(d, "Scene");
            let n0 = h.st.doc.features.len();
            let m = h.st.model.clone();
            eprintln!("  {} features, {} faces, {} triangles, {} edges", n0, m.as_ref().map_or(0, |m| m.faces.len()), m.as_ref().map_or(0, |m| m.triangles.len()), m.as_ref().map_or(0, |m| m.edges.len()));
            let stats = |v: &[f64]| {
                let mut s = v.to_vec();
                s.sort_by(|a, b| a.total_cmp(b));
                (s[s.len() / 2], *s.last().unwrap_or(&0.0))
            };
            let c = h.screen_of(h.st.camera.target);
            let (a, b) = (pos2(c.x - 300.0, c.y - 220.0), pos2(c.x + 300.0, c.y + 220.0));
            // the pointer swept over the part, a frame per move
            let sweep = |h: &mut Harness, n: usize| -> Vec<f64> {
                (0..=n)
                    .map(|i| {
                        h.pending.push(Event::PointerMoved(a + (b - a) * (i as f32 / n as f32)));
                        let f = h.frame_timed();
                        f[0] + f[1]
                    })
                    .collect()
            };
            // a rectangle from the view's corner over the part
            let marquee = |h: &mut Harness, n: usize| -> Vec<f64> {
                let from = pos2(a.x - 60.0, a.y - 40.0);
                h.press(from, true);
                let v: Vec<f64> = (1..=n)
                    .map(|i| {
                        h.pending.push(Event::PointerMoved(from + (b - from) * (i as f32 / n as f32)));
                        let f = h.frame_timed();
                        f[0] + f[1]
                    })
                    .collect();
                let t = Instant::now();
                h.press(b, false);
                h.step();
                let mut v = v;
                v.push(t.elapsed().as_secs_f64() * 1e3);
                v
            };
            for xray in [false, true] {
                if h.st.xray != xray {
                    h.hold(Modifiers::ALT);
                    h.key(egui::Key::X);
                    h.hold(Modifiers::NONE);
                    h.settle();
                }
                for (k, name) in [(egui::Key::F8, "Object"), (egui::Key::F11, "Face"), (egui::Key::F10, "Edge"), (egui::Key::F9, "Vertex")] {
                    h.key(k);
                    h.steps(3);
                    let hv = stats(&sweep(&mut h, 40));
                    let mq = marquee(&mut h, 30);
                    let (release, mv) = (*mq.last().unwrap(), stats(&mq[..mq.len() - 1]));
                    let picked = match name {
                        "Object" => h.st.selection.len(),
                        "Face" => h.st.face_sel.len(),
                        "Edge" => h.st.edge_sel.len(),
                        _ => h.st.vert_sel.len(),
                    };
                    eprintln!("  {name}{}: hover {:.1} ms / {:.1} max · rectangle {:.1} / {:.1} max, release {:.1} ms, {picked} picked", if xray { " (X-ray)" } else { "" }, hv.0, hv.1, mv.0, mv.1, release);
                    h.key(egui::Key::Escape);
                    h.steps(2);
                }
            }
            h.hold(Modifiers::ALT);
            h.key(egui::Key::X);
            h.hold(Modifiers::NONE);
            h.settle();
            // tools over the part
            for (k, name) in [(egui::Key::K, "Knife"), (egui::Key::B, "Cube"), (egui::Key::C, "Cylinder"), (egui::Key::L, "Sketch"), (egui::Key::M, "Forms")] {
                h.key(egui::Key::F8);
                h.key(k);
                h.steps(3);
                let hv = stats(&sweep(&mut h, 40));
                eprintln!("  {name} over the part: {:.1} ms / {:.1} max", hv.0, hv.1);
                h.key(egui::Key::Escape);
                h.key(egui::Key::Q);
                h.steps(2);
            }
            // a click on the part in Object mode, a double-click in Face mode
            h.key(egui::Key::F8);
            h.move_to(c);
            h.steps(2);
            let t = Instant::now();
            h.click(c);
            let click = t.elapsed().as_secs_f64() * 1e3 / 4.0;
            let sel = h.st.selection.clone();
            let rest = stats(&(0..10).map(|_| { let f = h.frame_timed(); f[0] + f[1] }).collect::<Vec<_>>());
            eprintln!("  click in Object mode: {:.1} ms a frame, selected {:?}, then at rest {:.1} ms / {:.1} max", click, sel, rest.0, rest.1);
            h.key(egui::Key::F11);
            let t = Instant::now();
            h.click(c);
            h.click(c);
            let dbl = t.elapsed().as_secs_f64() * 1e3 / 8.0;
            eprintln!("  double-click in Face mode: {:.1} ms a frame, {} faces linked", dbl, h.st.face_sel.len());
            h.key(egui::Key::Escape);
            h.key(egui::Key::F8);
            // Isolate on and off, hide and show, delete and undo: until the
            // kernel's model is there
            if let Some(&id) = sel.first() {
                h.st.selection = vec![id];
                h.steps(2);
                let timed = |h: &mut Harness, what: &str, f: &mut dyn FnMut(&mut Harness)| {
                    let t = Instant::now();
                    f(h);
                    h.step();
                    let first = t.elapsed().as_secs_f64() * 1e3;
                    h.settle();
                    eprintln!("  {what}: first frame {:.0} ms, the kernel's model after {:.0} ms ({} errors)", first, t.elapsed().as_secs_f64() * 1e3, h.st.model.as_ref().map_or(0, |m| m.errors.len()));
                };
                timed(&mut h, "Isolate on", &mut |h| h.st.toggle_isolate());
                timed(&mut h, "Isolate off", &mut |h| h.st.toggle_isolate());
                timed(&mut h, "Duplicate", &mut |h| h.st.duplicate_selected());
                timed(&mut h, "undo", &mut |h| h.st.undo_doc());
                h.st.selection = vec![id];
                timed(&mut h, "Delete", &mut |h| h.st.delete_selected());
                timed(&mut h, "undo", &mut |h| h.st.undo_doc());
                timed(&mut h, "redo", &mut |h| h.st.redo_doc());
                timed(&mut h, "undo", &mut |h| h.st.undo_doc());
            }
            eprintln!("  features {} (were {n0})", h.st.doc.features.len());
        }
    }

    if want("isopc") {
        // his scene of 10 h 50 (FORME_DOC), his camera, the Pill picked,
        // Ctrl + I with the pointer over the view
        if let Ok(p) = std::env::var("FORME_DOC") {
            let d = Doc::from_json(&std::fs::read_to_string(p).unwrap()).unwrap();
            h.reset(d, "Scene");
            h.st.camera.target = Vec3::new(37.909, 52.647, -120.267);
            h.st.camera.dist = 511.876;
            h.st.camera.pitch = 7.614f32.to_radians();
            h.st.camera.yaw = 10.415f32.to_radians();
            h.steps(2);
            h.settle();
            h.st.selection = vec![107];
            h.move_to(pos2(900.0, 500.0));
            let cam0 = h.st.camera;
            for k in 0..4 {
                h.hold(Modifiers::CTRL);
                h.key(egui::Key::I);
                h.hold(Modifiers::NONE);
                for _ in 0..30 {
                    h.move_to(pos2(900.0 + k as f32, 500.0));
                }
                eprintln!("  isolate {}: camera {:?} {} (from {:?} {}) anim {}", h.st.isolate.is_some(), h.st.camera.target, h.st.camera.dist, cam0.target, cam0.dist, h.st.cam_anim.is_some());
            }
        }
    }
    if want("nov23") {
        // Romain's list of 23 nov., 7 h 04 to 7 h 12
        use nurbs_kernel::doc::{CurveKind, CurveOp};
        use nurbs_kernel::{Comp, FaceRef, Push, Tweak};
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let errors = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        // 1. a 2D boolean's corners rounded where its curves cross ("Il
        // faut créer des points à fillet aux intersections")
        h.reset(Doc::default(), "Corners");
        h.st.camera.frame(Vec3::new(-30.0, 0.0, -30.0), Vec3::new(30.0, 5.0, 25.0));
        h.st.camera.pitch = 1.2;
        h.steps(2);
        let w = |x: f32, z: f32| Vec3::new(x, 0.0, z);
        for (k, a, b) in [(CurveKind::Rectangle, w(-25.0, -5.0), w(25.0, 22.0)), (CurveKind::Circle, w(0.0, -10.0), w(16.0, -10.0))] {
            h.st.arm_curve(k);
            h.steps(1);
            let (pa, pb) = (h.screen_of(a), h.screen_of(b));
            h.drag(pa, pb, 8, false);
            h.steps(1);
            h.press(pb, false);
            h.steps(2);
        }
        let ids: Vec<_> = h.st.doc.features.iter().map(|f| f.id).collect();
        h.st.selection = ids.clone();
        h.st.make_curve_bool(CurveOp::Union);
        h.settle();
        let b = *h.st.selection.first().unwrap();
        h.st.select(None, false);
        h.key(egui::Key::F9);
        h.steps(2);
        let corners = h.st.bool_corners();
        eprintln!("  boolean corners: {:?}", corners.iter().map(|c| (c.0, (c.1 * 100.0).round() / 100.0, c.2)).collect::<Vec<_>>());
        h.shot("zero-nov23-1-corners");
        // the two where the circle meets the rectangle's side, picked by clicks
        let cross: Vec<DVec3> = corners.iter().filter(|c| c.1.z < -4.0).map(|c| c.1).collect();
        for (k, q) in cross.iter().enumerate() {
            if k > 0 {
                h.hold(Modifiers::SHIFT);
            }
            h.click(h.screen_of(q.as_vec3()));
            h.hold(Modifiers::NONE);
        }
        eprintln!("  picked {:?} -> {} corners of the boolean", h.st.vert_sel.iter().map(|v| (*v * 100.0).round() / 100.0).collect::<Vec<_>>(), h.st.picked_bool_corners().len());
        h.st.set_bool_corners(4.0, false, true);
        h.st.end_live();
        h.settle();
        eprintln!("  rounded: {:?}, errors {:?}", h.st.doc.feature(b).and_then(|f| f.shape_bool.clone()).map(|s| s.corners), errors(&h));
        h.shot("zero-nov23-2-rounded");
        // a chamfer on one, then the boolean pulled into a solid
        h.st.vert_sel.truncate(1);
        h.st.set_bool_corners(3.0, true, true);
        h.st.end_live();
        h.key(egui::Key::F8);
        h.st.selection = vec![b];
        h.steps(2);
        h.st.arm_push(PushKind::Extrude, None);
        h.steps(1);
        let c = h.screen_of(w(0.0, 10.0));
        h.move_to(c);
        h.steps(1);
        h.move_to(c + vec2(0.0, -60.0));
        h.steps(1);
        h.press(c + vec2(0.0, -60.0), false);
        h.settle();
        eprintln!("  extruded: {:?}, errors {:?}", h.st.doc.feature(b).map(|f| f.prim), errors(&h));
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.st.camera.pitch = 0.6;
        h.settle();
        h.shot("zero-nov23-3-extruded");

        // 2. after a Mirror, an Extrude made on this side only
        let mut d = Doc::default();
        let blk = d.add(Op::Add, Prim::Box { x: 20.0, y: 30.0, z: 20.0 }, DVec3::new(20.0, 0.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(blk).unwrap().name = "Leg".into();
        h.reset(d, "Mirror side");
        h.st.camera.dist *= 1.6;
        h.st.camera.yaw += 0.5;
        h.settle();
        let mir = h.st.add_mirror(0).unwrap_or(0);
        h.settle();
        h.st.select(None, false);
        let mut push = 0;
        h.st.edit("Extrude", |d| push = d.add_push(Push { face: FaceRef { tag: tag(blk, 1), at: DVec3::new(10.0, 15.0, 0.0) }, inset: 4.0, depth: 6.0, keep: false, draft: 0.0 }));
        h.settle();
        eprintln!("  toast {:?}, after mirror {}, errors {:?}", h.st.toast.as_ref().map(|t| t.text.clone()), h.st.after_mirror(push), errors(&h));
        h.st.selection = vec![push];
        h.steps(3);
        h.shot("zero-nov23-4-both-sides");
        h.st.set_one_side(push, true);
        h.settle();
        let vol = |h: &Harness| h.st.model.as_ref().and_then(|m| m.bounds()).map(|(lo, hi)| (lo[0], hi[0]));
        eprintln!("  this side only: x {:?}, errors {:?}", vol(&h), errors(&h));
        h.steps(3);
        h.shot("zero-nov23-5-one-side");
        // the toast's "Always this side": the Mirror's later steps all on
        // their own side (its window says so), a second Extrude too
        h.st.set_one_side(push, false);
        h.settle();
        h.st.toast_act(nurbs_app::state::ToastAct::MirrorSingle(push));
        h.settle();
        eprintln!("  mirror single: {:?}, x {:?}, errors {:?}", h.st.doc.feature(mir).and_then(|f| f.mirror).map(|m| m.single), vol(&h), errors(&h));
        let mut p2 = 0;
        h.st.edit("Extrude", |d| p2 = d.add_push(Push { face: FaceRef { tag: tag(blk, 4), at: DVec3::new(20.0, 15.0, 10.0) }, inset: 3.0, depth: 4.0, keep: false, draft: 0.0 }));
        h.settle();
        eprintln!("  second extrude: toast {:?}, z {:?}", h.st.toast.as_ref().map(|t| t.text.clone()), h.st.model.as_ref().and_then(|m| m.bounds()).map(|(lo, hi)| (lo[2], hi[2])));
        let _ = p2;
        h.st.selection = vec![mir];
        h.steps(3);
        h.shot("zero-nov23-5b-mirror-single");

        // 3. the face of an inset left as a line moved out along its
        // normal: walls made, no refusal
        let mut d = Doc::default();
        let blk = d.add(Op::Add, Prim::Box { x: 30.0, y: 30.0, z: 30.0 }, DVec3::new(0.0, 0.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(blk).unwrap().name = "Block".into();
        d.add_round(4.0, false, vec![EdgeRef { faces: [tag(blk, 0), tag(blk, 3)], at: DVec3::new(15.0, 0.0, 0.0) }]);
        let ins = d.add_push(Push { face: FaceRef { tag: tag(blk, 0), at: DVec3::new(15.0, 15.0, 0.0) }, inset: 3.0, depth: 0.0, keep: false, draft: 0.0 });
        h.reset(d, "Move inset face");
        h.st.camera.yaw += 0.8;
        h.settle();
        eprintln!("  inset made, errors {:?}", errors(&h));
        let mut t = Tweak::new(vec![Comp::Face(FaceRef { tag: tag(ins, 1), at: DVec3::new(15.0, 15.0, 0.0) })]).unwrap();
        t.delta = DVec3::new(5.0, 0.0, 0.0);
        let mut mv = 0;
        h.st.edit("Move face", |d| mv = d.add_tweak(t.clone()));
        h.settle();
        eprintln!("  moved out 5: errors {:?}, x to {:?}", errors(&h), vol(&h).map(|v| v.1));
        h.steps(3);
        h.shot("zero-nov23-6-move-inset-face");
        h.st.edit("Move face", |d| d.feature_mut(mv).unwrap().tweak.as_mut().unwrap().delta = DVec3::new(-4.0, 0.0, 0.0));
        h.settle();
        eprintln!("  moved in 4: errors {:?}, x to {:?}", errors(&h), vol(&h).map(|v| v.1));
        h.steps(3);
        h.shot("zero-nov23-7-move-inset-face-in");

        // 4. Shift + drag on the move gizmo's arrow with a face picked: an
        // extrusion, not a move
        h.st.undo_doc();
        h.st.undo_doc();
        h.settle();
        h.key(egui::Key::F11);
        let top = h.screen_of(Vec3::new(0.0, 30.0, 0.0));
        h.click(top);
        h.key(egui::Key::W);
        h.steps(2);
        let n0 = h.st.doc.features.len();
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Y) - s0).normalized();
        let grab = s0 + dir * 55.0;
        h.hold(Modifiers::SHIFT);
        h.drag(grab, grab + dir * 70.0, 10, false);
        h.steps(1);
        h.press(grab + dir * 70.0, false);
        h.hold(Modifiers::NONE);
        h.settle();
        let made: Vec<String> = h.st.doc.features[n0.min(h.st.doc.features.len())..].iter().map(|f| format!("{} {:?}", f.name, f.push.as_ref().map(|p| p.depth))).collect();
        eprintln!("  shift + drag on the arrow made {made:?}, errors {:?}", errors(&h));
        h.steps(3);
        h.shot("zero-nov23-8-shift-gizmo");

        // 6. Bridge: two legs under a block, their inner faces picked and
        // joined ("Il faut un Bridge tool"), then the same with a Mirror
        let mut d = Doc::default();
        let top = d.add(Op::Add, Prim::Box { x: 60.0, y: 12.0, z: 20.0 }, DVec3::new(0.0, 30.0, 0.0), DQuat::IDENTITY);
        let l1 = d.add(Op::Add, Prim::Box { x: 8.0, y: 30.0, z: 16.0 }, DVec3::new(-14.0, 0.0, 0.0), DQuat::IDENTITY);
        let l2 = d.add(Op::Add, Prim::Box { x: 8.0, y: 30.0, z: 16.0 }, DVec3::new(14.0, 0.0, 0.0), DQuat::IDENTITY);
        d.add_round(5.0, false, vec![EdgeRef { faces: [tag(l1, 3), tag(l1, 1)], at: DVec3::new(-18.0, 0.0, 0.0) }]);
        d.add_round(5.0, false, vec![EdgeRef { faces: [tag(l2, 3), tag(l2, 0)], at: DVec3::new(18.0, 0.0, 0.0) }]);
        let _ = top;
        h.reset(d, "Bridge");
        h.st.camera.yaw += 0.35;
        h.settle();
        h.key(egui::Key::F11);
        // the two inner faces (the far one is turned away from the eye:
        // picked as a click on it would)
        let inner = |h: &Harness, t: i64| h.st.model.as_ref().and_then(|m| m.faces.iter().position(|f| f.tag.map(|x| x.pack()) == Some(t)));
        for (t, at) in [(tag(l1, 0), DVec3::new(-10.0, 15.0, 0.0)), (tag(l2, 1), DVec3::new(10.0, 15.0, 0.0))] {
            let i = inner(&h, t).expect("an inner face");
            let r = h.st.face_ref(i, at).expect("its ref");
            h.st.face_sel.push(r);
        }
        h.steps(3);
        eprintln!("  faces picked {:?}", h.st.face_sel.iter().map(|r| FaceTag::unpack(r.tag)).collect::<Vec<_>>());
        h.shot("zero-nov23-10-bridge-picked");
        let br = h.st.add_bridge();
        h.settle();
        eprintln!("  bridge {br:?}: faces {:?}, errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), errors(&h));
        h.st.select(None, false);
        h.steps(3);
        h.shot("zero-nov23-11-bridged");

        // 5. the rectangle in Object mode takes an element it only touches
        let mut d = Doc::default();
        let a = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::new(-20.0, 0.0, 0.0), DQuat::IDENTITY);
        let b2 = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::new(20.0, 0.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Rectangle");
        h.settle();
        h.key(egui::Key::Q);
        let p0 = h.screen_of(Vec3::new(-14.0, 25.0, 0.0));
        let p1 = h.screen_of(Vec3::new(-6.0, 12.0, 0.0));
        h.drag(p0, p1, 8, true);
        h.steps(2);
        eprintln!("  rectangle over a corner of {a}: selection {:?} (other {b2})", h.st.selection);
        h.shot("zero-nov23-9-marquee");
    }
    if want("sym") {
        // a shape's own symmetry (Romain 23 nov., 21 h 03: "Chaque objet
        // doit avoir sa symétrie en local"): a block 60 mm off the origin,
        // turned 30°, Alt + M on it: its hole and a fillet on its +X end made
        // on both sides of its own plane, which turns with it
        use nurbs_kernel::{EdgeRef, FaceRef, Push};
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut d = Doc::default();
        let q = DQuat::from_rotation_y(30f64.to_radians());
        let o = DVec3::new(60.0, 0.0, 0.0);
        let w = |l: DVec3| o + q * l;
        let b = d.add(Op::Add, Prim::Box { x: 50.0, y: 16.0, z: 24.0 }, o, q);
        d.feature_mut(b).unwrap().name = "Body".into();
        let h0 = d.add(Op::Carve, Prim::Cylinder { radius: 4.0, height: 24.0 }, w(DVec3::new(14.0, -4.0, 0.0)), q);
        d.feature_mut(h0).unwrap().name = "Hole".into();
        d.add_round(3.0, false, vec![EdgeRef { faces: [tag(b, 0), tag(b, 2)], at: w(DVec3::new(25.0, 16.0, 0.0)) }]);
        d.add_push(Push { face: FaceRef { tag: tag(b, 4), at: w(DVec3::new(15.0, 8.0, 12.0)) }, inset: 3.0, depth: -2.0, keep: false, draft: 0.0 });
        h.reset(d, "Symmetry");
        h.st.settings.mirror_bar = true;
        h.st.settings.mirror_plane = true;
        h.settle();
        h.key(egui::Key::Escape);
        h.st.selection = vec![b];
        h.st.frame_selection();
        h.settle();
        h.move_to(pos2(1500.0, 120.0));
        h.steps(3);
        h.shot("zero-sym-1-before");
        let faces = |h: &Harness| h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0);
        let errors = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        eprintln!("  before: {} faces {:?}", faces(&h), errors(&h));
        h.hold(Modifiers { alt: true, ..Default::default() });
        h.key(egui::Key::M);
        h.hold(Modifiers::default());
        h.settle();
        h.settle();
        h.steps(3);
        eprintln!("  Alt + M: sym {:?}, {} faces {:?}, toast {:?}", h.st.doc.feature(b).and_then(|f| f.sym), faces(&h), errors(&h), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.shot("zero-sym-2-on");
        // across its own Z instead
        h.st.set_local_sym(Some(nurbs_kernel::Sym { axis: 2, flip: false, ..Default::default() }));
        h.settle();
        h.settle();
        h.steps(3);
        eprintln!("  its Z: {} faces {:?}", faces(&h), errors(&h));
        h.shot("zero-sym-3-z");
        h.st.set_local_sym(Some(nurbs_kernel::Sym { axis: 0, flip: false, ..Default::default() }));
        h.settle();
        // nothing selected: the bar is the scene's Mirror again
        h.key(egui::Key::Escape);
        h.st.selection.clear();
        h.settle();
        h.steps(3);
        h.shot("zero-sym-4-deselected");
    }

    if want("sym-axes") {
        // a shape's own symmetry on several axes (the list of 18 Dec., point
        // 7): X / Y / Z in the Mirror bar are toggles; a pocket near a
        // corner of a block's top, a fillet on that corner's upright edge, an inset
        // on its +X end, made across each plane and each pair of them
        use nurbs_kernel::{EdgeRef, FaceRef, Push};
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut d = Doc::default();
        let q = DQuat::from_rotation_y(25f64.to_radians());
        let o = DVec3::new(20.0, 0.0, 0.0);
        let w = |l: DVec3| o + q * l;
        let b = d.add(Op::Add, Prim::Box { x: 50.0, y: 16.0, z: 36.0 }, o, q);
        d.feature_mut(b).unwrap().name = "Body".into();
        let h0 = d.add(Op::Carve, Prim::Cylinder { radius: 3.5, height: 8.0 }, w(DVec3::new(15.0, 12.0, 10.0)), q);
        d.feature_mut(h0).unwrap().name = "Pocket".into();
        d.add_round(3.0, false, vec![EdgeRef { faces: [tag(b, 0), tag(b, 4)], at: w(DVec3::new(25.0, 8.0, 18.0)) }]);
        d.add_push(Push { face: FaceRef { tag: tag(b, 0), at: w(DVec3::new(25.0, 8.0, 6.0)) }, inset: 2.5, depth: -2.0, keep: false, draft: 0.0 });
        h.reset(d, "Symmetry axes");
        h.st.settings.mirror_bar = true;
        h.st.settings.mirror_plane = true;
        h.settle();
        h.key(egui::Key::Escape);
        h.st.selection = vec![b];
        h.st.frame_selection();
        h.settle();
        h.move_to(pos2(1500.0, 120.0));
        h.steps(3);
        let faces = |h: &Harness, id: u32| h.st.model.as_ref().map(|m| m.faces.iter().filter(|f| f.tag.map(|t| t.feature) == Some(id)).count()).unwrap_or(0);
        let all = |h: &Harness| h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0);
        let errors = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        let sym = |h: &Harness| h.st.doc.feature(b).and_then(|f| f.sym).map(|s| s.axis_name()).unwrap_or("off".into());
        let say = |h: &Harness, what: &str| eprintln!("  {what}: sym {}, {} faces, the pocket's {}, {:?}, toast {:?}", sym(h), all(h), faces(h, h0), errors(h), h.st.toast.as_ref().map(|t| t.text.clone()));
        say(&h, "before");
        h.shot("zero-sym-axes-1-before");
        h.hold(Modifiers { alt: true, ..Default::default() });
        h.key(egui::Key::M);
        h.hold(Modifiers::default());
        h.settle();
        h.settle();
        h.steps(3);
        say(&h, "Alt + M");
        let seg = |h: &Harness, i: usize| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new(("sym-bar-axis", i, "rect")))).map(|r| r.center());
        let click_axis = |h: &mut Harness, i: usize, what: &str| {
            match seg(h, i) {
                Some(p) => {
                    h.steps(30);
                    h.click(p);
                    h.settle();
                    h.settle();
                    h.steps(3);
                    say(h, what);
                }
                None => eprintln!("  !! {what}: the axis button is not drawn"),
            }
        };
        click_axis(&mut h, 2, "Z clicked");
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        eprintln!("  X + Z, four pockets: {}", ok(sym(&h) == "X + Z" && faces(&h, h0) == 8 && errors(&h).is_empty()));
        h.shot("zero-sym-axes-2-xz");
        click_axis(&mut h, 1, "Y clicked");
        eprintln!("  X + Y + Z, eight pockets (four under it): {}", ok(sym(&h) == "X + Y + Z" && faces(&h, h0) == 16 && errors(&h).is_empty()));
        h.shot("zero-sym-axes-3-xyz");
        h.st.camera.orbit(0.0, -150.0);
        h.steps(3);
        h.shot("zero-sym-axes-3b-xyz-below");
        h.st.camera.orbit(0.0, 150.0);
        h.steps(3);
        click_axis(&mut h, 0, "X clicked");
        eprintln!("  Y + Z, four pockets: {}", ok(sym(&h) == "Y + Z" && faces(&h, h0) == 8 && errors(&h).is_empty()));
        h.shot("zero-sym-axes-4-yz");
        // Ctrl + Z back to X + Z, Ctrl + Y again
        h.hold(Modifiers { ctrl: true, ..Default::default() });
        h.key(egui::Key::Z);
        h.key(egui::Key::Z);
        h.hold(Modifiers::default());
        h.settle();
        h.settle();
        say(&h, "Ctrl + Z twice");
        eprintln!("  undone to X + Z: {}", ok(sym(&h) == "X + Z" && faces(&h, h0) == 8));
        h.hold(Modifiers { ctrl: true, ..Default::default() });
        h.key(egui::Key::Y);
        h.hold(Modifiers::default());
        h.settle();
        h.settle();
        say(&h, "Ctrl + Y");
        eprintln!("  redone to X + Y + Z: {}", ok(sym(&h) == "X + Y + Z"));
        // a sketch not symmetric (an L) made so across its X and Z, its −Z
        // side kept
        let mut d = Doc::default();
        let l = d.add(Op::Add, Prim::Profile { x: 40.0, y: 12.0, z: 40.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(l).unwrap().name = "L".into();
        d.feature_mut(l).unwrap().profile = Some(nurbs_kernel::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.0], [0.0, 0.0], [0.0, 0.5], [-0.5, 0.5]], smooth: vec![false; 6], corner: vec![], tension: vec![], open: false, spline: false });
        h.reset(d, "Symmetry axes L");
        h.st.settings.mirror_bar = true;
        h.st.settings.mirror_plane = true;
        h.settle();
        h.st.selection = vec![l];
        h.settle();
        h.steps(3);
        h.shot("zero-sym-axes-5-l");
        h.st.set_local_sym(nurbs_kernel::Sym::of(0b101, 0b100));
        h.settle();
        h.settle();
        h.steps(3);
        let vol = |h: &Harness| {
            h.st.model.as_ref().map_or(0.0, |m| {
                let p = |i: u32| DVec3::from_array(m.positions[i as usize].map(|x| x as f64));
                m.triangles.iter().map(|t| p(t[0]).dot(p(t[1]).cross(p(t[2]))) / 6.0).sum::<f64>()
            })
        };
        eprintln!("  L across X and Z, −Z kept: {:.0} mm³ (the whole square 19200) {:?} {}", vol(&h), errors(&h), ok((vol(&h) - 19200.0).abs() < 20.0));
        h.shot("zero-sym-axes-6-l-xz");
    }

    if want("step-export") {
        // The list of 18 Dec.: the part written as a STEP file (AP214, mm)
        // that other CAD programs open, each Object a named, coloured
        // product. The test part and a pin apart (two Objects, the pin in
        // material 2), the Documents dialog's Export STEP, the file read
        // back: its products, solids, colours and exact surfaces.
        let docs = format!("{out}/docs");
        std::env::set_var("FORME_DOCS", &docs);
        let mut doc = test_part();
        let pin = doc.add(Op::Add, Prim::Cylinder { radius: 4.0, height: 18.0 }, DVec3::new(45.0, 0.0, 0.0), DQuat::IDENTITY);
        doc.feature_mut(pin).unwrap().name = "Pin".into();
        doc.feature_mut(pin).unwrap().material = 2;
        h.reset(doc, "Step test");
        h.settle();
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        let names: Vec<String> = h.st.doc.objects.iter().map(|o| o.name.clone()).collect();
        eprintln!("  Objects: {names:?}");
        h.st.files_open = true;
        h.steps(30);
        h.shot("step-export/01-documents");
        h.st.files_open = false;
        let path = h.st.step_path();
        let _ = std::fs::remove_file(&path);
        h.st.export_step();
        h.steps(2);
        let waited = Instant::now();
        while h.st.step_waiting.is_some() && waited.elapsed() < Duration::from_secs(60) {
            h.step();
            std::thread::sleep(Duration::from_millis(10));
        }
        h.steps(3);
        let toast = h.st.toast.as_ref().map(|t| t.text.clone());
        let text = std::fs::read_to_string(&path).unwrap_or_default();
        let count = |k: &str| text.matches(k).count();
        eprintln!("  written {:?}: {} bytes in {:.1} s | toast {:?}", path, text.len(), waited.elapsed().as_secs_f64(), toast);
        eprintln!("  solids {} colours {} cylinders {} planes {} | mm {} | every Object named {}", count("MANIFOLD_SOLID_BREP"), count("COLOUR_RGB"), count("CYLINDRICAL_SURFACE"), count("PLANE("), ok(text.contains("SI_UNIT(.MILLI.,.METRE.)")), ok(names.iter().all(|n| text.contains(&format!("'{n}'")))));
        eprintln!("  two solids, two colours or more, exact cylinders: {}", ok(count("MANIFOLD_SOLID_BREP") == 2 && count("COLOUR_RGB") >= 2 && count("CYLINDRICAL_SURFACE") >= 2));
        h.shot("step-export/02-saved");
        // nothing to write
        h.reset(Doc::default(), "Empty");
        h.settle();
        h.st.export_step();
        h.steps(2);
        eprintln!("  an empty scene: {:?} {}", h.st.toast.as_ref().map(|t| t.text.clone()), ok(h.st.step_waiting.is_none()));
    }

    if want("bevel-mod") {
        // Romain 19 Dec., 10 h 55: a modifier stack on an Object, its first
        // modifier a Bevel of every hard edge, as geometry or drawn only,
        // on / off. The test part's Object picked, a Bevel added (0.5 mm),
        // its radius dragged, seen close as geometry then as a look, off and
        // on with Alt + B, a cylinder added later takes it, too big: the
        // largest that works, undo, saved and read again.
        let doc = test_part();
        let block = doc.features.iter().find(|f| f.name == "Block").map(|f| f.id).unwrap();
        h.reset(doc, "Bevel modifier");
        h.key_now(egui::Key::Num4);
        h.settle();
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        let wide = |h: &mut Harness| {
            h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
            h.st.camera.frame(Vec3::new(-26.0, -2.0, -20.0), Vec3::new(26.0, 32.0, 20.0));
            h.st.camera.yaw = 0.62;
            h.st.camera.pitch = 0.42;
            h.steps(4);
            h.settle();
        };
        let close = |h: &mut Harness| {
            h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
            h.st.camera.frame(Vec3::new(-2.0, 10.0, 2.0), Vec3::new(22.0, 31.0, 16.0));
            h.st.camera.yaw = 0.62;
            h.st.camera.pitch = 0.42;
            h.steps(4);
            h.settle();
        };
        wide(&mut h);
        let at = h.screen_of(Vec3::new(-15.0, 8.0, 15.0));
        h.click(at);
        h.steps(3);
        h.settle();
        let ob = h.st.doc.object_of(block);
        eprintln!("  the Object picked: {:?} of {:?}: {}", h.st.selection, ob, ok(ob.is_some() && h.st.selection.len() == 4));
        h.shot("bevel-mod/01-object");
        let Some(ob) = ob else { return };
        let bevel_sub = nurbs_kernel::model::BEVEL_SUB;
        let faces = |h: &Harness| h.st.model.as_ref().map_or(0, |m| m.faces.iter().filter(|f| f.tag.is_some_and(|t| t.sub == bevel_sub)).count());
        let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        let say = |h: &Harness, what: &str| {
            let m = h.st.doc.object(ob).and_then(|o| o.mods.first().cloned());
            eprintln!("  {what}: {:?} | {} bevel faces, {} faces | made {:?} | errors {:?} | undo {} | toast {:?}", m.map(|m| (m.on, m.look, m.chamfer, m.size, m.angle)), faces(h), h.st.model.as_ref().map_or(0, |m| m.faces.len()), h.st.modifier_made(ob), errs(h), h.st.undo.len(), h.st.toast.as_ref().map(|t| t.text.clone()));
        };
        let n0 = h.st.undo.len();
        let plain_faces = h.st.model.as_ref().map_or(0, |m| m.faces.len());
        // the card's "+ Bevel modifier"
        h.st.add_bevel_modifier(ob);
        h.steps(3);
        h.settle();
        say(&h, "Bevel added");
        eprintln!("  every hard edge rounded, one undo step: {}", ok(faces(&h) > 12 && errs(&h).is_empty() && h.st.undo.len() == n0 + 1));
        h.shot("bevel-mod/02-geometry");
        // its radius dragged on the card
        let row = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::SLIDER_ROW, "Bevel radius".to_string()))));
        match row {
            Some(r) => {
                let y = r.max.y - 11.0;
                let x0 = r.min.x + r.width() * (0.5f32 / 20.0).max(0.02) + 4.0;
                h.steps(30);
                h.drag(pos2(x0, y), pos2(x0 + r.width() * 0.035, y), 10, true);
                h.steps(3);
                h.settle();
                say(&h, "radius dragged");
                let size = h.st.doc.object(ob).and_then(|o| o.mods.first()).map_or(0.0, |m| m.size);
                eprintln!("  radius raised in one undo step: {}", ok(size > 0.6 && h.st.undo.len() == n0 + 2));
            }
            None => eprintln!("  !! the card's Bevel radius row is not drawn"),
        }
        h.st.set_modifier(ob, 0, "Bevel radius", |m| m.size = 1.0);
        h.settle();
        close(&mut h);
        say(&h, "1 mm, geometry");
        h.shot("bevel-mod/03-geometry-close");
        let macro_cam = |h: &mut Harness| {
            h.st.camera.target = Vec3::new(14.0, 18.0, 14.0);
            h.st.camera.dist *= 0.42;
            h.steps(4);
            h.settle();
        };
        let keep_cam = (h.st.camera.target, h.st.camera.dist);
        macro_cam(&mut h);
        h.shot("bevel-mod/03b-geometry-macro");
        h.st.camera.target = keep_cam.0;
        h.st.camera.dist = keep_cam.1;
        h.steps(2);
        let geo_faces = faces(&h);
        // drawn only: the part sharp again, the shading turned
        h.st.set_modifier(ob, 0, "Bevel as a look", |m| m.look = true);
        h.steps(3);
        h.settle();
        say(&h, "as a look");
        eprintln!("  a look: no bevel face, the plain part's faces: {}", ok(faces(&h) == 0 && h.st.model.as_ref().map_or(0, |m| m.faces.len()) == plain_faces));
        h.shot("bevel-mod/04-look-close");
        macro_cam(&mut h);
        h.shot("bevel-mod/04b-look-macro");
        h.st.camera.target = keep_cam.0;
        h.st.camera.dist = keep_cam.1;
        h.steps(2);
        // Alt + B: off, then on
        h.hold(Modifiers { alt: true, ..Default::default() });
        h.key(egui::Key::B);
        h.hold(Modifiers::default());
        h.steps(3);
        h.settle();
        say(&h, "Alt + B");
        eprintln!("  off: {}", ok(h.st.doc.object(ob).is_some_and(|o| !o.mods[0].on)));
        h.shot("bevel-mod/05-off-close");
        h.hold(Modifiers { alt: true, ..Default::default() });
        h.key(egui::Key::B);
        h.hold(Modifiers::default());
        h.st.set_modifier(ob, 0, "Bevel as geometry", |m| m.look = false);
        h.steps(3);
        h.settle();
        say(&h, "on, geometry");
        eprintln!("  on again as geometry: {}", ok(faces(&h) == geo_faces));
        // a shape made later in the Object takes it: a post on the Block
        let post = {
            let mut d = h.st.doc.clone();
            let id = d.add(Op::Add, Prim::Cylinder { radius: 3.0, height: 6.0 }, DVec3::new(-12.0, 20.0, 8.0), DQuat::IDENTITY);
            d.feature_mut(id).unwrap().name = "Post".into();
            if let Some(o) = d.object_mut(ob) {
                o.members.push(id);
            }
            h.st.edit("New Cylinder", |x| *x = d);
            id
        };
        h.steps(3);
        h.settle();
        say(&h, "a post added");
        eprintln!("  the post rounded too: {} (post {post})", ok(faces(&h) > geo_faces && errs(&h).is_empty()));
        wide(&mut h);
        h.shot("bevel-mod/06-post");
        // too big: the largest that works
        h.st.set_modifier(ob, 0, "Bevel radius", |m| m.size = 6.0);
        h.steps(3);
        h.settle();
        say(&h, "6 mm asked");
        eprintln!("  the largest that works, the size asked kept: {}", ok(h.st.modifier_made(ob).is_some_and(|l| l < 6.0) && h.st.doc.object(ob).is_some_and(|o| o.mods[0].size == 6.0)));
        h.shot("bevel-mod/07-limit");
        // a chamfer
        h.st.set_modifier(ob, 0, "Bevel radius", |m| m.size = 1.0);
        h.st.set_modifier(ob, 0, "Bevel chamfer", |m| m.chamfer = true);
        h.steps(3);
        h.settle();
        say(&h, "chamfer");
        close(&mut h);
        h.shot("bevel-mod/08-chamfer-close");
        // undo back to before the modifier, redo
        let before = h.st.undo.len() - n0;
        for _ in 0..before {
            h.hold(Modifiers { ctrl: true, ..Default::default() });
            h.key(egui::Key::Z);
            h.hold(Modifiers::default());
            h.steps(2);
        }
        h.settle();
        say(&h, "undone");
        eprintln!("  back to the plain part: {}", ok(faces(&h) == 0 && h.st.doc.object(ob).is_some_and(|o| o.mods.is_empty())));
        for _ in 0..before {
            h.hold(Modifiers { ctrl: true, ..Default::default() });
            h.key(egui::Key::Y);
            h.hold(Modifiers::default());
            h.steps(2);
        }
        h.settle();
        say(&h, "redone");
        let json = serde_json::to_string(&h.st.doc).unwrap();
        let back: Doc = serde_json::from_str(&json).unwrap();
        eprintln!("  saved and read again: {}", ok(back.objects == h.st.doc.objects && json.contains("\"mods\"")));
    }
    if want("ref-image") {
        // a reference image in the view (the list of 18 Dec.): a picture
        // imported seen along the view's axis (Front), behind the part and
        // as wide as it, its card; its opacity dragged on its slider (one
        // undo step); seen in 3D; over the part; turned to the Right view;
        // Ctrl + Z / Y; removed and back; saved and read again
        let png = format!("{}/ref-image-test.png", h.out);
        {
            // a drawing: a pale sheet, a grid, the block's front outline in
            // dark ink, a red circle where the boss is
            let (w, ht) = (960u32, 540u32);
            let mut im = image::RgbaImage::from_pixel(w, ht, image::Rgba([236, 232, 222, 255]));
            for y in 0..ht {
                for x in 0..w {
                    let ink = |c: [u8; 4]| image::Rgba(c);
                    let on_grid = x % 60 == 0 || y % 60 == 0;
                    let (fx, fy) = (x as f32 / w as f32, y as f32 / ht as f32);
                    let border = (fx > 0.18 && fx < 0.82 && fy > 0.30 && fy < 0.80) && ((fx - 0.18).abs() < 0.004 || (fx - 0.82).abs() < 0.004 || (fy - 0.30).abs() < 0.007 || (fy - 0.80).abs() < 0.007);
                    let (dx, dy) = ((fx - 0.62) * w as f32, (fy - 0.22) * ht as f32);
                    let ring = ((dx * dx + dy * dy).sqrt() - 50.0).abs() < 4.0;
                    if border {
                        im.put_pixel(x, y, ink([30, 34, 44, 255]));
                    } else if ring {
                        im.put_pixel(x, y, ink([200, 40, 30, 255]));
                    } else if on_grid {
                        im.put_pixel(x, y, ink([196, 200, 210, 255]));
                    }
                }
            }
            if let Some(dir) = std::path::Path::new(&png).parent() {
                let _ = std::fs::create_dir_all(dir);
            }
            im.save(&png).expect("the test picture");
        }
        h.reset(test_part(), "Test part");
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Front);
        h.st.frame_all();
        h.settle();
        h.steps(30);
        let n0 = h.st.undo.len();
        // as a picture dropped on the window does
        h.st.import_image(&png);
        for _ in 0..400 {
            h.steps(1);
            if h.st.images.pixels(&png).is_some() {
                break;
            }
        }
        h.steps(3);
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        let img = |h: &Harness| h.st.doc.images.first().cloned();
        let say = |h: &Harness, what: &str| match img(h) {
            Some(i) => eprintln!("  {what}: {} view, centre [{:.1}, {:.1}, {:.1}], width {:.1}, opacity {:.2}, over {}, turn {:.1}, read {}, selected {}, undo +{}, toast {:?}", i.view_name(), i.centre.x, i.centre.y, i.centre.z, i.width, i.opacity, i.over, i.turn, h.st.images.pixels(&i.path).is_some(), h.st.image_sel == Some(i.id), h.st.undo.len() - n0, h.st.toast.as_ref().map(|t| t.text.clone())),
            None => eprintln!("  {what}: no image, undo +{}", h.st.undo.len() - n0),
        };
        say(&h, "imported");
        let part_back = h.st.model.as_ref().and_then(|m| m.bounds()).map(|(lo, _)| lo[2] as f64).unwrap_or(0.0);
        eprintln!("  Front, behind the part, read, one undo step: {}", ok(img(&h).is_some_and(|i| i.axis == 2 && i.centre.z < part_back && h.st.images.pixels(&i.path).is_some()) && h.st.undo.len() == n0 + 1));
        h.shot("zero-ref-image-1-front");
        // the opacity's slider dragged to 90 %
        let row = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::SLIDER_ROW, "Opacity".to_string()))));
        match row {
            Some(r) => {
                let y = r.max.y - 11.0;
                let x0 = r.min.x + r.width() * 0.6;
                h.steps(30);
                h.drag(pos2(x0, y), pos2(r.min.x + r.width() * 0.9, y), 10, true);
                h.steps(3);
                say(&h, "opacity dragged");
                eprintln!("  opacity raised in one undo step: {}", ok(img(&h).is_some_and(|i| i.opacity > 0.8) && h.st.undo.len() == n0 + 2));
            }
            None => eprintln!("  !! the card's Opacity row is not drawn"),
        }
        h.shot("zero-ref-image-2-opacity");
        // seen in 3D: hidden where the part is in front
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
        h.st.camera.yaw = 0.55;
        h.st.camera.pitch = 0.25;
        h.st.camera.dist *= 1.5;
        h.steps(3);
        h.shot("zero-ref-image-3-3d");
        let id = img(&h).unwrap().id;
        h.st.set_image(id, "Image over the part", |i| i.over = true);
        h.steps(3);
        say(&h, "over the part");
        h.shot("zero-ref-image-4-over");
        h.st.set_image(id, "Image over the part", |i| i.over = false);
        h.st.set_image_view(id, 0);
        h.steps(3);
        say(&h, "Right view");
        let part_lo_x = h.st.model.as_ref().and_then(|m| m.bounds()).map(|(lo, _)| lo[0] as f64).unwrap_or(0.0);
        eprintln!("  Right, behind the part along X: {}", ok(img(&h).is_some_and(|i| i.axis == 0 && i.centre.x < part_lo_x)));
        h.shot("zero-ref-image-5-right");
        h.hold(Modifiers { ctrl: true, ..Default::default() });
        h.key(egui::Key::Z);
        h.hold(Modifiers::default());
        h.steps(3);
        say(&h, "Ctrl + Z");
        eprintln!("  back to Front: {}", ok(img(&h).is_some_and(|i| i.axis == 2)));
        h.hold(Modifiers { ctrl: true, ..Default::default() });
        h.key(egui::Key::Y);
        h.hold(Modifiers::default());
        h.steps(3);
        say(&h, "Ctrl + Y");
        eprintln!("  Right again: {}", ok(img(&h).is_some_and(|i| i.axis == 0)));
        // saved and read again
        let json = serde_json::to_string(&h.st.doc).unwrap();
        let back: Doc = serde_json::from_str(&json).unwrap();
        eprintln!("  saved and read again: {}", ok(back.images == h.st.doc.images && !back.images.is_empty()));
        let plain = serde_json::to_string(&test_part()).unwrap();
        eprintln!("  a document with no image saved as before: {}", ok(!plain.contains("images")));
        h.st.remove_image(id);
        h.steps(3);
        say(&h, "removed");
        h.hold(Modifiers { ctrl: true, ..Default::default() });
        h.key(egui::Key::Z);
        h.hold(Modifiers::default());
        h.steps(3);
        say(&h, "Ctrl + Z");
        eprintln!("  back after Remove: {}", ok(img(&h).is_some()));
        // the outliner's row and the card, in the Front view again
        h.st.select_image(id);
        h.st.look_at_image(id);
        h.settle();
        h.steps(30);
        h.shot("zero-ref-image-6-look-at");
    }

    if want("mirror-bar") {
        // the Mirror bar (Romain 23 nov., 14 h 15): its icon in the top
        // bar, On / X Y Z / Offset / Keep / Steps after it / Plane, and the
        // selection's state
        use nurbs_kernel::{FaceRef, Push};
        let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        let mut d = Doc::default();
        let leg = d.add(Op::Add, Prim::Box { x: 20.0, y: 30.0, z: 20.0 }, DVec3::new(20.0, 0.0, 0.0), DQuat::IDENTITY);
        d.feature_mut(leg).unwrap().name = "Leg".into();
        h.reset(d, "Mirror bar");
        h.st.camera.dist *= 1.6;
        h.st.camera.yaw += 0.5;
        h.st.settings.mirror_bar = true;
        h.st.settings.mirror_plane = true;
        h.settle();
        h.shot("zero-mirror-bar-1-none");
        h.st.set_scene_mirror_on(true, 0);
        h.settle();
        h.st.selection = vec![leg];
        h.steps(3);
        eprintln!("  on: {} mirrors, state {:?}", h.st.scene_mirror_ids().len(), h.st.mirror_state());
        h.shot("zero-mirror-bar-2-on-leg");
        let mut push = 0;
        h.st.edit("Extrude", |d| push = d.add_push(Push { face: FaceRef { tag: tag(leg, 4), at: DVec3::new(20.0, 15.0, 10.0) }, inset: 4.0, depth: 5.0, keep: false, draft: 0.0 }));
        h.settle();
        h.st.selection = vec![push];
        h.steps(3);
        eprintln!("  extrude: state {:?}", h.st.mirror_state());
        h.shot("zero-mirror-bar-3-step-both");
        let m = h.st.scene_mirror().and_then(|f| f.mirror).unwrap();
        h.st.set_scene_mirror(nurbs_kernel::Mirror { single: true, ..m }, true);
        h.st.end_live();
        h.settle();
        h.steps(3);
        eprintln!("  steps after it on one side: state {:?}, errors {:?}", h.st.mirror_state(), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-mirror-bar-4-this-side");
        h.st.settings.mirror_plane = false;
        h.st.set_scene_mirror_on(false, 0);
        h.settle();
        h.steps(3);
        eprintln!("  off: on {}, x {:?}", h.st.scene_mirror_on(), h.st.model.as_ref().and_then(|m| m.bounds()).map(|(lo, hi)| (lo[0], hi[0])));
        h.shot("zero-mirror-bar-5-off");
    }

    if want("nav") {
        // the navigation with a pen's tip alone (Romain 22 nov., 16 h 49:
        // "La navigation doit pouvoir se faire full stylet"): the island at
        // the view's top right, its ball dragged and its axes tapped, Zoom,
        // Pan, Frame; then Alt + Shift / Alt + Ctrl with the tip, the pen's
        // button as Alt
        use nurbs_app::camera::ViewPreset;
        use nurbs_app::nav;
        h.reset(test_part(), "Test part");
        // off by default on the PC (Settings › Display › Navigation buttons)
        h.st.settings.nav = true;
        h.steps(2);
        let cam = |h: &Harness| format!("yaw {:.3} pitch {:.3} dist {:.1} target [{:.1}, {:.1}, {:.1}] {:?}", h.st.camera.yaw, h.st.camera.pitch, h.st.camera.dist, h.st.camera.target.x, h.st.camera.target.y, h.st.camera.target.z, h.st.camera.preset_of());
        let r = nav::rects(&h.ctx).expect("the navigation island");
        eprintln!("  island: ball {:?} zoom {:?} pan {:?} frame {:?}", r.ball, r.zoom, r.pan, r.frame);
        eprintln!("  start: {}", cam(&h));
        h.move_to(r.ball.center() + vec2(-14.0, 20.0));
        h.steps(2);
        h.shot("zero-nav-1-island");
        // the ball dragged: the view turns
        let c = r.ball.center();
        h.drag(c + vec2(-14.0, 20.0), c + vec2(70.0, 34.0), 14, false);
        eprintln!("  ball dragged: {}", cam(&h));
        h.shot("zero-nav-2-orbit");
        h.press(c + vec2(70.0, 34.0), false);
        h.steps(2);
        // an axis tapped: the view along it, again: the other side
        let tap = |h: &mut Harness, axis: usize, sign: f32| {
            let c = nav::rects(&h.ctx).unwrap().ball.center();
            let dots = nav::axis_dots(&h.st, c);
            // the dot nearest the eye of those on that axis and side
            let d = dots.iter().rev().find(|d| d.axis == axis && d.sign == sign).copied().unwrap();
            h.click(d.at);
            h.settle();
        };
        tap(&mut h, 0, 1.0);
        eprintln!("  +X tapped: {}", cam(&h));
        h.move_to(r.ball.center() + vec2(0.0, 200.0));
        h.steps(2);
        h.shot("zero-nav-3-right");
        tap(&mut h, 0, 1.0);
        eprintln!("  +X again: {}", cam(&h));
        h.shot("zero-nav-4-left");
        tap(&mut h, 1, 1.0);
        eprintln!("  +Y tapped: {}", cam(&h));
        h.shot("zero-nav-5-top");
        // back to 3D, then Zoom and Pan dragged with the tip
        h.st.camera.preset(ViewPreset::Perspective);
        h.st.frame_all();
        h.settle();
        let d0 = h.st.camera.dist;
        let z = r.zoom.center();
        h.drag(z, z + vec2(0.0, -90.0), 12, false);
        eprintln!("  zoom dragged up 90: dist {:.1} → {:.1}", d0, h.st.camera.dist);
        h.shot("zero-nav-6-zoom");
        h.press(z + vec2(0.0, -90.0), false);
        h.steps(2);
        let t0 = h.st.camera.target;
        let p = r.pan.center();
        h.drag(p, p + vec2(-160.0, 60.0), 12, false);
        eprintln!("  pan dragged: target {:?} → {:?}", t0, h.st.camera.target);
        h.shot("zero-nav-7-pan");
        h.press(p + vec2(-160.0, 60.0), false);
        h.steps(2);
        h.click(r.frame.center());
        h.settle();
        eprintln!("  frame: {}", cam(&h));
        h.shot("zero-nav-8-frame");
        // with the keyboard: Alt + Shift + tip pans, Alt + Ctrl + tip zooms
        // (in the view, on empty space: nothing picked)
        let e = pos2(560.0, 240.0);
        let (t0, d0) = (h.st.camera.target, h.st.camera.dist);
        h.hold(Modifiers { alt: true, shift: true, ..Default::default() });
        h.drag(e, e + vec2(120.0, 0.0), 10, true);
        h.hold(Modifiers { alt: true, ctrl: true, ..Default::default() });
        let target_moved = (h.st.camera.target - t0).length();
        h.drag(e, e + vec2(0.0, 90.0), 10, true);
        h.hold(Modifiers::NONE);
        eprintln!("  Alt + Shift: target moved {:.1} mm · Alt + Ctrl: dist {:.1} → {:.1} · selection {:?}", target_moved, d0, h.st.camera.dist, h.st.selection);
        // the pen's button held (Windows Ink): the tip's drag turns the view
        // and picks nothing, even when it starts on the part
        h.st.frame_all();
        h.settle();
        let y0 = h.st.camera.yaw;
        nurbs_app::pen::set_barrel(true);
        let on_part = h.screen_of(Vec3::new(14.0, 6.0, 15.0));
        eprintln!("  pen button held: {} (on the part at {:?})", nurbs_app::pen::barrel(), on_part);
        h.drag(on_part, on_part + vec2(90.0, 0.0), 10, true);
        nurbs_app::pen::set_barrel(false);
        eprintln!("  pen button + drag on the part: yaw {:.3} → {:.3} · selection {:?} (nothing picked)", y0, h.st.camera.yaw, h.st.selection);
        // a shape's window placed: not over the island
        h.click(on_part);
        h.settle();
        let pop = h.ctx.memory(|m| m.area_rect(egui::Id::new("op-pop")));
        let nav_r = h.ctx.memory(|m| m.area_rect(egui::Id::new("nav")));
        eprintln!("  window {:?} island {:?} overlap {}", pop, nav_r, pop.zip(nav_r).map(|(a, b)| a.intersects(b)).unwrap_or(false));
        h.shot("zero-nav-9-window");
        // the setting hides it
        h.st.settings.nav = false;
        h.steps(2);
        eprintln!("  hidden: {}", nav::rects(&h.ctx).is_none());
        h.shot("zero-nav-10-hidden");
        h.st.settings.nav = true;
    }

    if want("isolate") {
        // Isolate (Romain 20 nov., 9 h 38, Maya): a block beside the test
        // part picked, the top bar's icon: it alone, framed; again: all
        let mut d = test_part();
        let b = d.add(Op::Add, Prim::Box { x: 20.0, y: 15.0, z: 20.0 }, glam::DVec3::new(70.0, 0.0, 0.0), glam::DQuat::IDENTITY);
        h.reset(d, "Part");
        h.st.camera.frame(Vec3::new(-40.0, 0.0, -30.0), Vec3::new(85.0, 30.0, 30.0));
        h.steps(2);
        h.settle();
        h.click(h.screen_of(Vec3::new(70.0, 15.0, 0.0)));
        eprintln!("  selected {:?} (block {b})", h.st.selection);
        let cam0 = h.st.camera;
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::I);
        h.hold(Modifiers::NONE);
        eprintln!("  at once: faces {} (animating {})", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.cam_anim.is_some());
        h.steps(6);
        h.shot("zero-isolate-0-at-once");
        h.settle();
        // (Romain 21 nov., 0 h 11: "NE PAS BOUGER LA CAMERA, pas de focus")
        let still = |a: &nurbs_app::camera::OrbitCamera, b: &nurbs_app::camera::OrbitCamera| (a.target - b.target).length() < 1e-4 && (a.dist - b.dist).abs() < 1e-4 && (a.yaw - b.yaw).abs() < 1e-5 && (a.pitch - b.pitch).abs() < 1e-5;
        eprintln!("  camera {:?} {} → {:?} {} (unmoved: {})", cam0.target, cam0.dist, h.st.camera.target, h.st.camera.dist, still(&cam0, &h.st.camera));
        eprintln!("  isolated {:?}: faces {}", h.st.isolate.as_ref().map(|i| i.ids.clone()), h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0));
        h.shot("zero-isolate-1-on");
        // the part's block picked by a face (Face mode), isolated with its hole, boss, slot
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Num2);
        h.hold(Modifiers::NONE);
        h.settle();
        h.st.camera.frame(Vec3::new(-40.0, 0.0, -30.0), Vec3::new(85.0, 30.0, 30.0));
        h.steps(2);
        h.click(h.screen_of(Vec3::new(-20.0, 10.0, 10.0)));
        eprintln!("  selected {:?}", h.st.selection);
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Num2);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  isolated {:?}: faces {}", h.st.isolated_ids(), h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0));
        h.shot("zero-isolate-2-part");
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::I);
        h.hold(Modifiers::NONE);
        eprintln!("  off at once: faces {}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0));
        h.settle();
        eprintln!("  off: faces {}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0));
        h.shot("zero-isolate-3-off");
        eprintln!("  camera after {:?} {}", h.st.camera.target, h.st.camera.dist);
        // F in Edge mode: the edge picked framed
        h.key(egui::Key::Num3);
        h.click(h.screen_of(Vec3::new(80.0, 20.0, 0.0)));
        eprintln!("  edges picked {}", h.st.edge_sel.len());
        h.key(egui::Key::F);
        h.settle();
        eprintln!("  F on the edge: {:?} {}", h.st.camera.target, h.st.camera.dist);
        h.shot("zero-isolate-4-f-edge");
        h.key(egui::Key::Num1);
        h.key(egui::Key::Escape);
        h.st.selection.clear();
        h.key(egui::Key::F);
        h.settle();
        eprintln!("  F on nothing: {:?} {}", h.st.camera.target, h.st.camera.dist);
    }

    if want("edges-depth") {
        // edges seen a little behind a face near its outline (Romain 20
        // nov., 9 h 30, his stacked pills with a groove): stacked pills, a
        // groove, a thin pill on top, seen from above and in front
        let mut d = Doc::default();
        let y = |d: &mut Doc, op: Op, x: f64, h: f64, z: f64, at: DVec3| {
            d.add(op, Prim::Box { x, y: h, z }, at, DQuat::IDENTITY);
            if op == Op::Add {
                for s in [-1.0, 1.0] {
                    d.add(op, Prim::Cylinder { radius: z * 0.5, height: h }, at + DVec3::new(s * x * 0.5, 0.0, 0.0), DQuat::IDENTITY);
                }
            }
        };
        y(&mut d, Op::Add, 80.0, 10.0, 30.0, DVec3::ZERO);
        y(&mut d, Op::Add, 76.0, 14.0, 22.0, DVec3::new(0.0, 10.0, 0.0));
        y(&mut d, Op::Carve, 70.0, 6.0, 5.0, DVec3::new(4.0, 19.0, 0.0));
        y(&mut d, Op::Add, 4.0, 20.0, 5.0, DVec3::new(-36.0, 24.0, -6.0));
        y(&mut d, Op::Add, 60.0, 30.0, 16.0, DVec3::new(10.0, 0.0, -40.0));
        h.reset(d, "Pills");
        h.st.camera.frame(Vec3::new(-45.0, 0.0, -50.0), Vec3::new(10.0, 45.0, 15.0));
        h.st.camera.yaw = -0.55;
        h.st.camera.pitch = 0.45;
        h.st.camera.dist *= 0.55;
        h.steps(3);
        h.settle();
        h.shot("zero-edges-depth-1");
        h.st.camera.yaw = 0.35;
        h.st.camera.pitch = 0.25;
        h.steps(3);
        h.shot("zero-edges-depth-2");
    }

    if want("align") {
        // Romain (20 nov. 7 h 22): a point of the moved piece, not only its
        // centre, lands on a point of interest it passes near
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        let b = d.add(Op::Add, Prim::Box { x: 10.0, y: 20.0, z: 30.0 }, glam::DVec3::new(69.63, 0.0, 0.0), glam::DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(80.0, 25.0, 20.0));
        h.steps(2);
        h.settle();
        // the pointer grabs the arrow, goes `by` along it, held for a shot
        let arrow = |h: &mut Harness, axis: Vec3, by: f32, name: &str| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + axis) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let to = h.screen_of(c + axis * by) - s0;
            h.drag(grab, grab + to, 10, false);
            h.steps(3);
            eprintln!("  snapped {:?}", h.st.snap_shown.as_ref().map(|s| (s.kind, s.pos, s.source)));
            h.shot(name);
            h.press(grab + to, false);
            h.steps(2);
            h.settle();
        };
        // Object mode: the small block along -X, its -X corners onto the
        // big one's +X corners (x 20): moved by -44.63, off the grid
        h.click(h.screen_of(Vec3::new(69.63, 20.0, 0.0)));
        eprintln!("  selected {:?}", h.st.selection);
        arrow(&mut h, Vec3::X, -44.0, "zero-align-1-object");
        eprintln!("  block at x {:?} (want 25)", h.st.doc.feature(b).map(|f| f.origin.x));
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  undone: block at x {:?}", h.st.doc.feature(b).map(|f| f.origin.x));
        // Face mode: the big block's top, +X and +Z faces copied, the copy
        // along +X: its +X corners onto the small block's -X ones (x 64.63)
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(0.0, 20.0, 0.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, 0.0)));
        h.click(h.screen_of(Vec3::new(0.0, 10.0, 15.0)));
        h.hold(Modifiers::CTRL);
        h.key(egui::Key::D);
        h.hold(Modifiers::NONE);
        h.settle();
        arrow(&mut h, Vec3::X, 46.0, "zero-align-2-copy");
        eprintln!(
            "  copy moved by {:?} (want x 44.63), errors {:?}",
            h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| t.delta),
            h.st.model.as_ref().map(|m| m.errors.clone())
        );
    }

    if want("surf-curve") {
        // a clean closed curve (Romain 20 nov., 13 h 05): the Path tool in
        // CURVE, five points on the ground, one made sharp, closed on its
        // first point; filled (Fill); a point moved with the gizmo in
        // Vertex mode; the Surface tool on its plane: a curve filled
        h.reset(Doc::default(), "Curves");
        h.st.camera.frame(Vec3::new(-40.0, 0.0, -30.0), Vec3::new(60.0, 5.0, 30.0));
        h.st.camera.pitch = 0.95;
        h.steps(2);
        h.key(egui::Key::P);
        h.st.surface_curve = true;
        h.steps(1);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        let pts = [(-30.0, 10.0), (-10.0, -22.0), (15.0, -14.0), (12.0, 18.0), (-14.0, 22.0)];
        for (x, z) in pts {
            let q = g(&h, x, z);
            h.move_to(q);
            h.click(q);
        }
        // the second point made sharp (Shift + click on it)
        h.hold(Modifiers::SHIFT);
        let q = g(&h, -10.0, -22.0);
        h.move_to(q);
        h.click(q);
        h.hold(Modifiers::NONE);
        let q = g(&h, -30.0, 10.0);
        h.move_to(q);
        h.steps(2);
        eprintln!("  sharp {:?}", h.st.sketch.as_ref().map(|k| k.sharp.clone()));
        h.shot("zero-surf-curve-1-drawing");
        h.click(q);
        h.settle();
        let id = h.st.doc.features.last().map(|f| f.id).unwrap();
        eprintln!("  made: {:?}", h.st.doc.feature(id).map(|f| (f.name.clone(), f.profile.as_ref().map(|p| (p.spline, p.open, p.smooth.clone())))));
        h.shot("zero-surf-curve-2-curve");
        h.st.set_curve_make(id, nurbs_app::surfaces::CurveMake::Fill);
        h.settle();
        eprintln!("  filled: faces {:?} edges {:?} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.edges.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-curve-3-filled");
        // Vertex mode: the fourth point picked and moved 12 mm along X
        h.key(egui::Key::Num2);
        h.steps(1);
        let v = nurbs_app::surfaces::path_point_pos(h.st.doc.feature(id).unwrap(), 3).unwrap();
        let q = h.screen_of(v.as_vec3());
        h.click(q);
        h.steps(2);
        eprintln!("  picked {:?} path points {:?} pivot {:?}", h.st.vert_sel.len(), h.st.picked_path_points(), h.st.pivot());
        let at = h.screen_of(h.st.pivot().unwrap().as_vec3());
        h.st.begin_drag(nurbs_app::state::Handle::Axis(0), [at.x, at.y]);
        let to = h.screen_of((v + DVec3::new(12.0, 0.0, 0.0)).as_vec3());
        h.st.update_drag([to.x, to.y]);
        h.st.end_drag();
        h.settle();
        eprintln!("  moved: point {:?} errors {:?}", nurbs_app::surfaces::path_point_pos(h.st.doc.feature(id).unwrap(), 3), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-curve-4-moved");
        // the Surface tool on its plane, LINEAR, a corner filleted: a curve
        // filled, editable
        h.key(egui::Key::Num1);
        h.st.selection.clear();
        h.key(egui::Key::U);
        h.st.surface_curve = false;
        h.steps(1);
        for (x, z) in [(30.0, -15.0), (55.0, -15.0), (55.0, 15.0), (30.0, 15.0)] {
            let q = g(&h, x, z);
            h.move_to(q);
            h.click(q);
        }
        h.hold(Modifiers::CTRL);
        h.drag(g(&h, 55.0, 15.0), g(&h, 55.0, 23.0), 8, false);
        h.steps(2);
        h.press(g(&h, 55.0, 23.0), false);
        h.hold(Modifiers::NONE);
        h.key(egui::Key::Enter);
        h.settle();
        let s = h.st.doc.features.last().cloned().unwrap();
        eprintln!("  surface: {} fill {} makes {:?} corners {:?} errors {:?}", s.name, s.fill, h.st.doc.makes(&s), s.profile.as_ref().map(|p| p.corner.clone()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-curve-5-surface");
    }

    if want("surf-revolve") {
        // Revolve (3ds Max's Lathe): a bottle's half profile drawn in
        // CURVE, its two ends on the axis (the box's left side), turned
        // into a solid; half a turn; its axis along X; a ring carved from
        // a block
        h.reset(Doc::default(), "Revolve");
        h.st.camera.frame(Vec3::new(-10.0, 0.0, -45.0), Vec3::new(30.0, 5.0, 5.0));
        h.st.camera.pitch = 1.3;
        h.st.camera.yaw = 0.0;
        h.steps(2);
        h.key(egui::Key::P);
        h.st.surface_curve = true;
        h.steps(1);
        let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
        let prof = [(0.0, 0.0), (10.0, 0.0), (10.0, -6.0), (6.0, -16.0), (7.0, -28.0), (4.0, -33.0), (4.0, -40.0), (0.0, -40.0)];
        for (x, z) in prof {
            let q = g(&h, x, z);
            h.move_to(q);
            h.click(q);
        }
        h.hold(Modifiers::SHIFT);
        for (x, z) in [(10.0, 0.0), (4.0, -40.0)] {
            let q = g(&h, x, z);
            h.move_to(q);
            h.click(q);
        }
        h.hold(Modifiers::NONE);
        h.shot("zero-surf-revolve-1-profile");
        h.key(egui::Key::Enter);
        h.settle();
        let id = h.st.doc.features.last().map(|f| f.id).unwrap();
        h.st.set_curve_make(id, nurbs_app::surfaces::CurveMake::Revolve);
        h.settle();
        let f = h.st.doc.feature(id).cloned().unwrap();
        eprintln!("  revolve: closes {} makes {:?} faces {:?} errors {:?}", f.revolve_closes(), h.st.doc.makes(&f), h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-revolve-2-top");
        h.st.camera.yaw = 0.6;
        h.st.camera.pitch = 0.35;
        h.st.camera.frame(Vec3::new(-12.0, -12.0, -42.0), Vec3::new(12.0, 12.0, 2.0));
        h.steps(2);
        h.shot("zero-surf-revolve-3-solid");
        let r = h.st.doc.feature(id).and_then(|f| f.revolve).unwrap();
        h.st.set_revolve(id, nurbs_kernel::Revolve { angle: 200.0, ..r }, "Revolve angle", true);
        h.st.end_live();
        h.settle();
        eprintln!("  200°: faces {:?} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-revolve-4-part");
        h.st.set_revolve(id, nurbs_kernel::Revolve { angle: 360.0, along_x: true, align: 1 }, "Revolve axis", true);
        h.st.end_live();
        h.settle();
        eprintln!("  axis X at its max side: makes {:?} faces {:?} errors {:?}", h.st.doc.makes(h.st.doc.feature(id).unwrap()), h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.st.camera.frame(Vec3::new(-15.0, -45.0, -50.0), Vec3::new(15.0, 45.0, 10.0));
        h.steps(2);
        h.shot("zero-surf-revolve-5-axis-x");
    }

    if want("surf-loft") {
        // Loft: a rounded rectangle on the ground, a circle 20 mm up, a
        // star 40 mm up: picked in that order, Loft (a solid); ruled; the
        // circle made bigger (the loft follows)
        use nurbs_kernel::doc::CurveKind;
        h.reset(Doc::default(), "Loft");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -25.0), Vec3::new(25.0, 45.0, 25.0));
        h.st.camera.pitch = 0.45;
        h.st.camera.yaw = 0.6;
        h.steps(2);
        let w = |x: f32, z: f32| Vec3::new(x, 0.0, z);
        let mut ids = vec![];
        for (k, a, b) in [(CurveKind::Rectangle, w(-18.0, -12.0), w(18.0, 12.0)), (CurveKind::Circle, w(0.0, 0.0), w(10.0, 0.0)), (CurveKind::Star, w(0.0, 0.0), w(9.0, 0.0))] {
            h.st.arm_curve(k);
            h.steps(1);
            let (pa, pb) = (h.screen_of(a), h.screen_of(b));
            h.drag(pa, pb, 8, false);
            h.steps(1);
            h.press(pb, false);
            h.steps(2);
            ids.push(h.st.doc.features.last().unwrap().id);
        }
        h.st.edit("Lift", |d| {
            if let Some(c) = d.feature_mut(ids[0]).and_then(|f| f.curve.as_mut()) {
                c.corner = 4.0;
            }
            d.feature_mut(ids[1]).unwrap().origin.y = 20.0;
            d.feature_mut(ids[2]).unwrap().origin.y = 40.0;
        });
        h.st.selection = ids.clone();
        h.steps(3);
        h.shot("zero-surf-loft-1-curves");
        h.st.make_loft();
        h.settle();
        let l = h.st.selection[0];
        eprintln!("  loft: makes {:?} faces {:?} errors {:?}", h.st.doc.makes(h.st.doc.feature(l).unwrap()), h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-loft-2-solid");
        h.st.set_loft_ruled(l, true);
        h.settle();
        eprintln!("  ruled: faces {:?} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-loft-3-ruled");
        h.st.set_loft_ruled(l, false);
        h.st.edit("Radius", |d| {
            let f = d.feature_mut(ids[1]).unwrap();
            let (Some(c), nurbs_kernel::Prim::Path { .. }) = (f.curve, f.prim) else { return };
            f.reshape_curve(c, 16.0);
        });
        h.st.selection = vec![l];
        h.settle();
        eprintln!("  circle grown: errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-surf-loft-4-follows");
    }

    if want("text") {
        // Text (19 Dec., the list of 18 Dec.): the rail's TEXT card, the
        // letters shown under the pointer on a plate's top, a click places
        // them (Add), the string typed over in its window; another font,
        // bigger letters; a text carved (Sub) into the plate's front; Ctrl
        // + Z / Y; written and read again.
        let mut doc = Doc::default();
        let plate = doc.add(Op::Add, Prim::Box { x: 90.0, y: 12.0, z: 50.0 }, DVec3::ZERO, DQuat::IDENTITY);
        doc.feature_mut(plate).unwrap().name = "Plate".into();
        h.reset(doc, "Text");
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
        h.st.camera.frame(Vec3::new(-50.0, 0.0, -30.0), Vec3::new(50.0, 14.0, 30.0));
        h.st.camera.yaw = 0.35;
        h.st.camera.pitch = 0.75;
        h.steps(4);
        h.settle();
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        let vol = |h: &Harness| {
            h.st.model.as_ref().map_or(0.0, |m| {
                let p = |i: u32| { let v = m.positions[i as usize]; DVec3::new(v[0] as f64, v[1] as f64, v[2] as f64) };
                m.triangles.iter().map(|t| p(t[0]).dot(p(t[1]).cross(p(t[2]))) / 6.0).sum::<f64>()
            })
        };
        let v0 = vol(&h);
        h.st.arm_text();
        let top = h.screen_of(Vec3::new(0.0, 12.0, 4.0));
        h.move_to(top);
        h.steps(3);
        h.shot("text/01-preview");
        let n0 = h.st.undo.len();
        h.click(top);
        h.settle();
        let t = h.st.selection.first().copied().unwrap_or(0);
        eprintln!("  placed: {:?} | tool {:?}", h.st.doc.feature(t).map(|f| (f.name.clone(), f.op, f.prim, f.text.clone())), h.st.tool);
        // the string typed over (it comes selected), Enter
        h.type_text("FORME 42");
        h.steps(2);
        h.key(egui::Key::Enter);
        h.settle();
        let v1 = vol(&h);
        let f = h.st.doc.feature(t).cloned();
        eprintln!("  typed: {:?} | volume {v0:.0} → {v1:.0} | errors {:?} | undo steps {}", f.as_ref().and_then(|f| f.text.as_ref().map(|t| t.string.clone())), errs(&h), h.st.undo.len() - n0);
        eprintln!("  the text placed and typed, standing 1 mm out, two undo steps: {}", ok(f.as_ref().and_then(|f| f.text.as_ref()).is_some_and(|x| x.string == "FORME 42") && v1 > v0 + 20.0 && errs(&h).is_empty() && h.st.undo.len() == n0 + 2));
        h.shot("text/02-typed");
        // another font, bigger letters, higher
        h.st.set_text(t, false, |x, size, depth| {
            x.font = nurbs_kernel::text::TextFont::Mono;
            *size = 12.0;
            *depth = 2.0;
        });
        h.settle();
        let v2 = vol(&h);
        let (w, z) = match h.st.doc.feature(t).map(|f| f.prim) { Some(Prim::Profile { x, z, .. }) => (x, z), _ => (0.0, 0.0) };
        eprintln!("  Mono, 12 mm, 2 mm high: {w:.1} × {z:.1} mm | volume {v2:.0} | errors {:?}: {}", errs(&h), ok(v2 > v1 && errs(&h).is_empty() && w > 60.0));
        h.shot("text/03-mono");
        // carved into the front face
        h.st.mode = Op::Carve;
        h.st.text.string = "SUB".into();
        h.st.text.size = 6.0;
        h.st.text.depth = 1.5;
        h.st.arm_text();
        h.st.camera.yaw = 0.2;
        h.st.camera.pitch = 0.3;
        h.steps(3);
        let front = h.screen_of(Vec3::new(0.0, 6.0, 25.0));
        h.move_to(front);
        h.steps(2);
        h.click(front);
        h.key(egui::Key::Enter);
        h.settle();
        let c = h.st.selection.first().copied().unwrap_or(0);
        let v3 = vol(&h);
        eprintln!("  carved: {:?} | volume {v2:.0} → {v3:.0} | errors {:?}: {}", h.st.doc.feature(c).map(|f| (f.op, f.origin, f.prim)), errs(&h), ok(v3 < v2 - 5.0 && errs(&h).is_empty()));
        h.shot("text/04-carved");
        h.st.selection = vec![];
        h.move_to(pos2(120.0, 820.0));
        h.steps(2);
        h.st.camera.pitch = 0.55;
        h.steps(2);
        h.settle();
        h.shot("text/05-both");
        // undo / redo
        h.st.undo_doc();
        h.settle();
        let vu = vol(&h);
        h.st.redo_doc();
        h.settle();
        eprintln!("  Ctrl + Z: {vu:.0}, Ctrl + Y: {:.0}: {}", vol(&h), ok((vu - v2).abs() < 1.0 && (vol(&h) - v3).abs() < 1.0));
        // written and read again
        let json = serde_json::to_string(&h.st.doc).unwrap();
        let back: Doc = serde_json::from_str(&json).unwrap();
        eprintln!("  written and read again: {}", ok(back.feature(t).and_then(|f| f.text.clone()) == h.st.doc.feature(t).and_then(|f| f.text.clone()) && back.feature(c).and_then(|f| f.text.clone()).is_some()));
    }

    if want("draft") {
        // A draft on an extrusion, a variable fillet, a chamfer of two
        // distances (19 Dec., the list of 18 Dec.): a block's top inset 5
        // and pulled 6 out, its card's Draft typed 10 (the boss narrower at
        // its end), then pushed 8 in (a pocket narrower at its floor); its
        // top front edge filleted 1 mm, "Variable radius" switched on and
        // its End radius typed 5 (1 at one end, 5 at the other), its ends
        // swapped; made a chamfer: "Two distances", 1 on one face and 4 on
        // the other, swapped; Ctrl + Z / Y.
        use nurbs_kernel::doc::{FaceRef, Push};
        let mut doc = Doc::default();
        let b = doc.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 40.0 }, DVec3::ZERO, DQuat::IDENTITY);
        doc.features.last_mut().unwrap().name = "Block".into();
        let tag = |sub: u16| FaceTag { feature: b, sub }.pack();
        let p = doc.add_push(Push { face: FaceRef { tag: tag(2), at: DVec3::new(0.0, 20.0, 0.0) }, inset: 5.0, depth: 6.0, keep: false, draft: 0.0 });
        h.reset(doc, "Draft");
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
        h.st.camera.frame(Vec3::new(-24.0, 0.0, -24.0), Vec3::new(24.0, 28.0, 24.0));
        h.st.camera.yaw = 0.5;
        h.st.camera.pitch = 0.45;
        h.steps(4);
        h.settle();
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        let volume = |h: &Harness| {
            h.st.model.as_ref().map_or(0.0, |m| {
                m.triangles
                    .iter()
                    .map(|t| {
                        let [a, b, c] = t.map(|k| Vec3::from_array(m.positions[k as usize]).as_dvec3());
                        a.dot(b.cross(c)) / 6.0
                    })
                    .sum::<f64>()
            })
        };
        let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        let row = |h: &Harness, label: &str| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::SLIDER_ROW, label.to_string()))));
        let switch = |h: &Harness, label: &str| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new((nurbs_app::widgets::TOGGLE_ROW, label.to_string()))));
        let type_in = |h: &mut Harness, label: &str, v: &str| -> bool {
            let Some(r) = row(h, label) else { return false };
            h.click(pos2(r.max.x - 39.0, r.min.y + 13.0));
            h.steps(2);
            h.key_now(egui::Key::End);
            for _ in 0..8 {
                h.key(egui::Key::Backspace);
            }
            h.type_text(v);
            h.key(egui::Key::Enter);
            h.settle();
            true
        };
        let v0 = 40.0 * 20.0 * 40.0;
        let frustum = |a: f64, hh: f64, deg: f64| {
            let s = a - 2.0 * hh * deg.to_radians().tan();
            hh / 3.0 * (a * a + s * s + a * s)
        };
        // 1. the extrusion selected, its Draft typed 10
        h.st.selection = vec![p];
        h.settle();
        h.shot("draft/01-straight");
        let typed = type_in(&mut h, "Draft", "10");
        let (v, e) = (volume(&h), errs(&h));
        let want = v0 + frustum(30.0, 6.0, 10.0);
        let d = h.st.doc.feature(p).and_then(|f| f.push.as_ref()).map_or(0.0, |q| q.draft);
        eprintln!("  draft typed 10: {d}°, volume {v:.1} (a frustum: {want:.1}), errors {e:?}: {}", ok(typed && (d - 10.0).abs() < 1e-9 && (v - want).abs() < 2.0 && e.is_empty()));
        h.shot("draft/02-boss-drafted");
        // 2. pushed in: a pocket narrower at its floor
        let typed = type_in(&mut h, "Depth", "-8");
        let (v, e) = (volume(&h), errs(&h));
        let want = v0 - frustum(30.0, 8.0, 10.0);
        let dp = h.st.doc.feature(p).and_then(|f| f.push.as_ref()).map_or(0.0, |q| q.depth);
        eprintln!("  depth -8 (typed {typed}: {dp}): volume {v:.1} (a pocket: {want:.1}), errors {e:?}: {}", ok(typed && (v - want).abs() < 2.0 && e.is_empty()));
        h.st.camera.pitch = 0.9;
        h.settle();
        h.shot("draft/03-pocket-drafted");
        h.st.camera.pitch = 0.45;
        // 3. the pocket gone, the top front edge filleted 1 mm, variable
        h.st.edit("Remove", |d| d.remove(&[p]));
        let mut f = 0;
        h.st.edit("Fillet", |d| f = d.add_round(1.0, false, vec![EdgeRef { faces: [tag(2), tag(4)], at: DVec3::new(0.0, 20.0, 20.0) }]));
        h.st.selection = vec![f];
        h.settle();
        let plain = volume(&h);
        let on = switch(&h, "Variable radius");
        if let Some(r) = on {
            h.click(r.center());
            h.settle();
        }
        let typed = type_in(&mut h, "End radius", "5");
        let r = h.st.doc.feature(f).and_then(|g| g.round.clone()).unwrap();
        let (v, e) = (volume(&h), errs(&h));
        // the front face's top at both ends: 1 below the top at one, 5 at the other
        let front_top = |h: &Harness, x: f32| h.st.model.as_ref().map_or(f32::MIN, |m| m.positions.iter().filter(|q| (q[2] - 20.0).abs() < 1e-4 && (q[0] - x).abs() < 1e-3).map(|q| q[1]).fold(f32::MIN, f32::max));
        let ends = (front_top(&h, -20.0), front_top(&h, 20.0));
        eprintln!("  variable radius: size {} → {}, from {:?}, volume {v:.1} (1 mm alone {plain:.1}), the front's top at the ends {ends:?}, errors {e:?}: {}", r.size, r.size2, r.from, ok(on.is_some() && typed && (r.size2 - 5.0).abs() < 1e-9 && r.from.is_some() && v < plain - 1.0 && e.is_empty() && ((ends.0 - 19.0).abs() < 1e-3 && (ends.1 - 15.0).abs() < 1e-3 || (ends.0 - 15.0).abs() < 1e-3 && (ends.1 - 19.0).abs() < 1e-3)));
        h.shot("draft/04-variable-fillet");
        let swap = |h: &mut Harness| {
            if let Some(r) = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new("round-swap"))) {
                h.click(r.center());
                h.settle();
                true
            } else {
                false
            }
        };
        let swapped = swap(&mut h);
        let after = (front_top(&h, -20.0), front_top(&h, 20.0));
        eprintln!("  ends swapped: the front's top {ends:?} → {after:?}: {}", ok(swapped && (after.0 - ends.1).abs() < 1e-3 && (after.1 - ends.0).abs() < 1e-3));
        h.shot("draft/05-variable-swapped");
        // 4. a chamfer of two distances: 1 then 4
        h.st.set_round(1.0, true, true);
        h.st.end_live();
        h.settle();
        let typed = type_in(&mut h, "Distance 2", "4");
        let (v, e) = (volume(&h), errs(&h));
        let a = front_top(&h, -20.0);
        eprintln!("  a chamfer of 1 and 4: volume {v:.1} ({:.1}), the front's top {a}, errors {e:?}: {}", v0 - 80.0, ok(typed && (v - (v0 - 80.0)).abs() < 1.0 && e.is_empty() && ((a - 16.0).abs() < 1e-3 || (a - 19.0).abs() < 1e-3)));
        h.shot("draft/06-chamfer-two");
        let swapped = swap(&mut h);
        let b2 = front_top(&h, -20.0);
        eprintln!("  faces swapped: the front's top {a} → {b2}: {}", ok(swapped && (a + b2 - 35.0).abs() < 1e-3));
        h.shot("draft/07-chamfer-swapped");
        // 5. Ctrl + Z, Ctrl + Y
        h.hold(Modifiers::CTRL);
        h.key_now(egui::Key::Z);
        h.hold(Modifiers::NONE);
        h.settle();
        let undone = front_top(&h, -20.0);
        h.hold(Modifiers::CTRL);
        h.key_now(egui::Key::Y);
        h.hold(Modifiers::NONE);
        h.settle();
        let redone = front_top(&h, -20.0);
        eprintln!("  Ctrl + Z {undone}, Ctrl + Y {redone}: {}", ok((undone - a).abs() < 1e-3 && (redone - b2).abs() < 1e-3));
    }

    if want("measure") {
        // Measure (19 Dec., the list of 18 Dec.): the test part read with
        // the Measure tool: a hole's rim, an edge; a corner to a corner; a
        // point on the top to one on the ground (the gap), the top to the
        // front (the angle), Ctrl held; the measures kept after the tool,
        // the last one taken away with Delete.
        h.reset(test_part(), "Measure");
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
        h.st.camera.frame(Vec3::new(-28.0, 0.0, -22.0), Vec3::new(28.0, 30.0, 22.0));
        h.st.camera.yaw = 0.45;
        h.st.camera.pitch = 0.5;
        h.steps(4);
        h.settle();
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        h.st.arm_measure();
        let rim = h.screen_of(Vec3::new(-15.0, 20.0, 0.0));
        h.move_to(rim);
        h.steps(3);
        let r1 = h.st.measure_reading([rim.x, rim.y], false).map(|r| r.text());
        eprintln!("  the hole's rim: {r1:?}: {}", ok(r1.as_deref().is_some_and(|t| t.contains("Ø 10,00"))));
        h.shot("measure/01-rim");
        let edge = h.screen_of(Vec3::new(-17.0, 20.0, 15.0));
        h.move_to(edge);
        h.steps(3);
        let r2 = h.st.measure_reading([edge.x, edge.y], false).map(|r| r.text());
        eprintln!("  the top front edge: {r2:?}: {}", ok(r2.as_deref().is_some_and(|t| t.contains("length 16,00"))));
        h.shot("measure/02-edge");
        // a corner to a corner
        let (a, b) = (h.screen_of(Vec3::new(-20.0, 20.0, 15.0)), h.screen_of(Vec3::new(20.0, 0.0, 15.0)));
        h.move_to(a);
        h.steps(2);
        h.click(a);
        h.steps(2);
        h.move_to(b);
        h.steps(3);
        h.shot("measure/03-pending");
        h.click(b);
        h.steps(2);
        let d1 = h.st.measures.first().map(|m| m.distance()).unwrap_or(0.0);
        eprintln!("  corner to corner: {d1:.3} (√2000 = 44.721): {}", ok((d1 - 2000f64.sqrt()).abs() < 1e-3));
        // free points (Ctrl): the top to the ground, the top to the front
        h.mods = egui::Modifiers::CTRL;
        for q in [Vec3::new(-14.0, 20.0, -9.0), Vec3::new(-14.0, 0.0, 26.0), Vec3::new(-14.0, 20.0, 6.0), Vec3::new(-12.0, 9.0, 15.0)] {
            let s = h.screen_of(q);
            h.move_to(s);
            h.steps(2);
            h.click(s);
            h.steps(2);
        }
        h.mods = egui::Modifiers::NONE;
        let faces: Vec<_> = h.st.measures.iter().map(|m| (m.label(), m.faces())).collect();
        eprintln!("  measures: {faces:?}");
        let gap = matches!(h.st.measures.get(1).and_then(|m| m.faces()), Some(nurbs_app::measure::Faces::Gap(g)) if (g - 20.0).abs() < 1e-3);
        let angle = matches!(h.st.measures.get(2).and_then(|m| m.faces()), Some(nurbs_app::measure::Faces::Angle(a)) if (a - 90.0).abs() < 0.1);
        eprintln!("  the top to the ground: gap 20; the top to the front: 90°: {}", ok(h.st.measures.len() == 3 && gap && angle));
        h.move_to(pos2(120.0, 820.0));
        h.steps(3);
        h.shot("measure/04-three");
        // the tool left: the measures stay; Delete with the tool: the last goes
        h.key(egui::Key::Escape);
        h.steps(3);
        h.shot("measure/05-kept");
        let kept = h.st.measures.len();
        h.st.arm_measure();
        h.steps(1);
        h.key(egui::Key::Delete);
        h.steps(2);
        eprintln!("  kept after the tool: {kept}, Delete: {}: {}", h.st.measures.len(), ok(kept == 3 && h.st.measures.len() == 2 && h.st.doc.features.len() == 4));
    }

    if want("sweep") {
        // Sweep (19 Dec., the list of 18 Dec.): curves swept along a path.
        // A circle at the start of a curve drawn over a block's top, picked
        // with it, Sub: a groove along the curve; a rounded rectangle at
        // the start of an L above: Add, a bent bar; the circle made bigger
        // (the groove follows); Ctrl + Z / Y.
        use nurbs_kernel::doc::{CurveKind, Profile};
        let mut doc = Doc::default();
        let block = doc.add(Op::Add, Prim::Box { x: 64.0, y: 16.0, z: 40.0 }, DVec3::ZERO, DQuat::IDENTITY);
        doc.feature_mut(block).unwrap().name = "Block".into();
        let path = |d: &mut Doc, pts: &[[f64; 2]], y: f64, spline: bool, name: &str| {
            let lo = pts.iter().fold([f64::MAX; 2], |a, q| [a[0].min(q[0]), a[1].min(q[1])]);
            let hi = pts.iter().fold([f64::MIN; 2], |a, q| [a[0].max(q[0]), a[1].max(q[1])]);
            let (w, dp) = ((hi[0] - lo[0]).max(0.01), (hi[1] - lo[1]).max(0.01));
            let c = [(lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5];
            let id = d.add(Op::Add, Prim::Path { x: w, z: dp }, DVec3::new(c[0], y, c[1]), DQuat::IDENTITY);
            let n = pts.len();
            let f = d.feature_mut(id).unwrap();
            f.name = name.into();
            f.profile = Some(Profile { points: pts.iter().map(|q| [(q[0] - c[0]) / w, (q[1] - c[1]) / dp]).collect(), smooth: vec![spline; n], corner: vec![], tension: vec![], open: true, spline });
            id
        };
        let groove = path(&mut doc, &[[-32.0, -6.0], [-10.0, 4.0], [10.0, -4.0], [32.0, 6.0]], 16.0, true, "Groove path");
        let circle = doc.add(Op::Add, Prim::Path { x: 6.0, z: 6.0 }, DVec3::new(-32.0, 16.0, -6.0), DQuat::IDENTITY);
        doc.feature_mut(circle).unwrap().curve = Some(CurveKind::Circle.new_curve());
        doc.feature_mut(circle).unwrap().name = "Circle".into();
        // an L in a plane above the block, its corner rounded
        let ell = path(&mut doc, &[[-30.0, -26.0], [30.0, -26.0], [30.0, 6.0]], 30.0, false, "L path");
        doc.feature_mut(ell).unwrap().profile.as_mut().unwrap().corner = vec![0.0, 6.0, 0.0];
        let bar = doc.add(Op::Add, Prim::Path { x: 8.0, z: 4.0 }, DVec3::new(-30.0, 30.0, -26.0), DQuat::IDENTITY);
        doc.feature_mut(bar).unwrap().curve = Some(CurveKind::Rectangle.new_curve());
        doc.feature_mut(bar).unwrap().name = "Bar section".into();
        doc.regen_curves();
        h.reset(doc, "Sweep");
        h.st.camera.preset(nurbs_app::camera::ViewPreset::Perspective);
        h.st.camera.frame(Vec3::new(-36.0, 0.0, -32.0), Vec3::new(36.0, 34.0, 24.0));
        h.st.camera.yaw = 0.55;
        h.st.camera.pitch = 0.5;
        h.steps(4);
        h.settle();
        let ok = |c: bool| if c { "ok" } else { "!! WRONG" };
        let errs = |h: &Harness| h.st.model.as_ref().map(|m| m.errors.clone()).unwrap_or_default();
        let vol = |h: &Harness| {
            h.st.model.as_ref().map_or(0.0, |m| {
                let p = |i: u32| { let v = m.positions[i as usize]; DVec3::new(v[0] as f64, v[1] as f64, v[2] as f64) };
                m.triangles.iter().map(|t| p(t[0]).dot(p(t[1]).cross(p(t[2]))) / 6.0).sum::<f64>()
            })
        };
        let v0 = vol(&h);
        // the circle, then the path: the Curves card's Sweep, as Sub
        h.key_now(egui::Key::Num4);
        h.st.selection = vec![circle, groove];
        h.steps(4);
        h.shot("sweep/01-curves");
        h.st.mode = Op::Carve;
        let n0 = h.st.undo.len();
        h.st.make_sweep();
        h.settle();
        let g = h.st.selection[0];
        let v1 = vol(&h);
        eprintln!("  groove: {:?} | volume {v0:.0} → {v1:.0} mm³ | errors {:?} | undo {}", h.st.doc.feature(g).map(|f| (f.name.clone(), f.op, f.loft.clone())), errs(&h), h.st.undo.len() - n0);
        eprintln!("  a groove cut along the curve, one undo step: {}", ok(v1 < v0 - 300.0 && errs(&h).is_empty() && h.st.undo.len() == n0 + 1));
        h.shot("sweep/02-groove");
        // the bar: section then L, Add
        h.st.mode = Op::Add;
        h.st.selection = vec![bar, ell];
        h.steps(2);
        h.st.make_sweep();
        h.settle();
        let _b = h.st.selection[0];
        let v2 = vol(&h);
        let want = 8.0 * 4.0 * (60.0 + 32.0);
        eprintln!("  bar: volume +{:.0} mm³ (8 × 4 × about 92 = {want:.0}) | errors {:?}", v2 - v1, errs(&h));
        eprintln!("  a bar along the L: {}", ok(((v2 - v1) - want).abs() < 0.1 * want && errs(&h).is_empty()));
        h.shot("sweep/03-bar");
        // the circle made bigger: the groove follows
        h.st.edit("Radius", |d| {
            let f = d.feature_mut(circle).unwrap();
            let Some(c) = f.curve else { return };
            f.reshape_curve(c, 5.0);
        });
        h.st.selection = vec![g];
        h.settle();
        let v3 = vol(&h);
        eprintln!("  the circle 10 mm across: volume {v2:.0} → {v3:.0} | errors {:?} | the groove follows: {}", errs(&h), ok(v3 < v2 - 300.0 && v3 > v2 - 4000.0 && errs(&h).is_empty()));
        h.shot("sweep/04-follows");
        h.st.selection = vec![];
        h.st.camera.yaw = 2.4;
        h.st.camera.pitch = 0.35;
        h.steps(3);
        h.settle();
        h.shot("sweep/05-behind");
        // too big for the curve's tightest bend: refused with its reason,
        // then Ctrl + Z
        h.st.edit("Radius", |d| {
            let f = d.feature_mut(circle).unwrap();
            let Some(c) = f.curve else { return };
            f.reshape_curve(c, 10.0);
        });
        h.settle();
        let e = errs(&h);
        eprintln!("  the circle 20 mm across: {:?} | refused, its reason said: {}", e, ok(e.iter().any(|m| m.contains("bend"))));
        h.shot("sweep/06-too-big");
        h.st.undo_doc();
        h.settle();
        // undo and redo (of the document)
        h.st.undo_doc();
        h.settle();
        let vu = vol(&h);
        h.st.redo_doc();
        h.settle();
        eprintln!("  Ctrl + Z: {vu:.0}, Ctrl + Y: {:.0}: {}", vol(&h), ok((vu - v2).abs() < 1.0 && (vol(&h) - v3).abs() < 1.0));
    }

    if want("forms") {
        // Forms (Romain 20 nov., 13 h 05: "le feeling… Nomad ou ZBrush…
        // une move brush"): M, a click on the ground makes a sphere; the
        // Move brush pulls its side out (shot during the stroke: the app's
        // own drawing of it); Mirror X and Move up: two ears; Inflate the
        // front; Shift: Smooth; a plain Cylinder pulled (it becomes a
        // form); More detail and a small Pinch; a Cube added through a form
        h.reset(Doc::default(), "Forms");
        let view = |h: &mut Harness| {
            h.st.camera.yaw = 0.35;
            h.st.camera.pitch = 0.35;
            h.st.camera.frame(Vec3::new(-24.0, 0.0, -20.0), Vec3::new(30.0, 38.0, 20.0));
            h.steps(2);
        };
        view(&mut h);
        h.key(egui::Key::M);
        let o = h.screen_of(Vec3::ZERO);
        h.move_to(o);
        h.click(o);
        h.settle();
        let id = h.st.doc.features.last().map(|f| f.id).unwrap();
        let info = |h: &Harness| {
            let f = h.st.doc.feature(id).unwrap();
            let fm = f.form.as_ref().unwrap();
            format!("{} {:?} {}×{} box {:?} faces {:?} errors {:?}", f.name, f.op, fm.nu, fm.nv, f.prim, h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()))
        };
        eprintln!("  new: {}", info(&h));
        // a point of the sphere (centre 0, 15, 0, radius 15) along a direction
        let on = |h: &Harness, d: Vec3| h.screen_of(Vec3::new(0.0, 15.0, 0.0) + d.normalize() * 14.0);
        let p = on(&h, Vec3::new(0.9, 0.0, 0.45));
        h.move_to(p);
        h.steps(2);
        h.shot("zero-forms-1-sphere");
        // Move: the right side pulled out
        let t0 = Instant::now();
        h.drag(p, p + vec2(150.0, -20.0), 10, false);
        h.steps(1);
        eprintln!("  stroke of 10 moves: {:?}, preview {}", t0.elapsed(), h.st.form_preview().is_some());
        h.shot("zero-forms-2-move-live");
        h.press(p + vec2(150.0, -20.0), false);
        let t0 = Instant::now();
        h.settle();
        eprintln!("  move: {} · fine model after {:?}", info(&h), t0.elapsed());
        h.shot("zero-forms-3-moved");
        // Mirror X: a point up on the left pulled up, both sides follow
        h.st.form.mirror = true;
        h.st.form.radius = 60.0;
        let p = on(&h, Vec3::new(-0.45, 0.8, 0.4));
        h.move_to(p);
        h.steps(2);
        h.shot("zero-forms-4-mirror-ring");
        h.drag(p, p + vec2(-10.0, -90.0), 10, true);
        h.settle();
        eprintln!("  mirror: {}", info(&h));
        h.move_to(p + vec2(-200.0, 200.0));
        h.steps(2);
        h.shot("zero-forms-5-mirror");
        // Inflate the front, then Shift: Smooth where the side was pulled
        h.st.form.mirror = false;
        h.st.form.radius = 70.0;
        h.st.form.brush = nurbs_app::forms::Brush::Inflate;
        let p = on(&h, Vec3::new(-0.2, -0.25, 1.0));
        h.drag(p, p + vec2(0.0, -50.0), 8, true);
        h.settle();
        eprintln!("  inflate: {}", info(&h));
        h.shot("zero-forms-6-inflate");
        // on the pulled side, half-way to its tip (the first stroke's press
        // moved along it, same view)
        let p = on(&h, Vec3::new(0.9, 0.0, 0.45)) + vec2(80.0, -12.0);
        h.st.form.radius = 110.0;
        h.st.form.intensity[2] = 0.8;
        h.hold(Modifiers::SHIFT);
        h.drag(p, p + vec2(0.0, 300.0), 12, true);
        h.hold(Modifiers::NONE);
        h.settle();
        eprintln!("  smooth: {} · undo: {:?}", info(&h), h.st.undo_labels().iter().rev().take(6).collect::<Vec<_>>());
        h.shot("zero-forms-7-smooth");
        // a plain Cylinder beside it: the Move brush makes it a form
        let mut cyl = 0;
        h.st.begin_live("Cylinder");
        h.st.live(|d| cyl = d.add(Op::Add, nurbs_kernel::Prim::Cylinder { radius: 10.0, height: 30.0 }, DVec3::new(48.0, 0.0, 0.0), glam::DQuat::IDENTITY));
        h.st.end_live();
        // framed wider on the right: the brush's window sits left of the
        // navigation island there
        h.st.camera.frame(Vec3::new(-24.0, 0.0, -20.0), Vec3::new(96.0, 45.0, 20.0));
        h.st.form.brush = nurbs_app::forms::Brush::Move;
        h.st.form.radius = 50.0;
        h.settle();
        let k = h.screen_of(Vec3::new(48.0, 27.0, 9.0));
        h.drag(k, k + vec2(60.0, -50.0), 8, true);
        h.settle();
        let f = h.st.doc.feature(cyl).unwrap();
        eprintln!("  cylinder: form {:?} errors {:?}", f.form.as_ref().map(|m| (m.kind, m.nu, m.nv)), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-forms-8-cylinder");
        // More detail on the sphere, then a small Pinch across its top
        h.st.selection = vec![id];
        h.st.form_detail(id);
        h.settle();
        eprintln!("  detail: {}", info(&h));
        h.st.form.brush = nurbs_app::forms::Brush::Flatten;
        h.st.form.radius = 55.0;
        h.st.form.intensity[3] = 1.0;
        view(&mut h);
        let p = on(&h, Vec3::new(-0.3, 0.0, 1.0));
        h.drag(p, p + vec2(0.0, 160.0), 8, true);
        h.settle();
        eprintln!("  flatten: {}", info(&h));
        h.st.form.brush = nurbs_app::forms::Brush::Pinch;
        h.st.form.radius = 45.0;
        let p = on(&h, Vec3::new(0.0, 0.75, 0.66));
        h.drag(p, p + vec2(0.0, 150.0), 8, true);
        h.settle();
        eprintln!("  pinch: {}", info(&h));
        h.st.camera.yaw = -0.25;
        h.steps(2);
        h.move_to(p + vec2(-300.0, 200.0));
        h.steps(2);
        h.shot("zero-forms-9-detail-flatten-pinch");
        // a Cube added through the form: one part
        h.key(egui::Key::Q);
        let mut b = 0;
        h.st.begin_live("Cube");
        h.st.live(|d| b = d.add(Op::Add, nurbs_kernel::Prim::Box { x: 60.0, y: 8.0, z: 24.0 }, DVec3::new(5.0, 2.0, 0.0), glam::DQuat::IDENTITY));
        h.st.end_live();
        h.st.selection.clear();
        h.st.camera.frame(Vec3::new(-35.0, 0.0, -30.0), Vec3::new(70.0, 45.0, 30.0));
        h.settle();
        eprintln!("  + cube {b}: faces {:?} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-forms-10-with-cube");
    }

    if want("curves") {
        // the Curves set (Romain 20 nov. 8 h 08, 3ds Max's Shapes): each
        // shape dragged on the ground, then its settings changed
        use nurbs_kernel::doc::CurveKind;
        h.reset(Doc::default(), "Curves");
        h.st.camera.frame(Vec3::new(-65.0, 0.0, -25.0), Vec3::new(115.0, 5.0, 25.0));
        h.st.camera.pitch = 1.1;
        h.steps(2);
        let say = |h: &Harness, what: &str| {
            for f in h.st.doc.features.iter() {
                if let (Some(c), nurbs_kernel::Prim::Path { x, z }) = (f.curve, f.prim) {
                    eprintln!("  {what}: {} {:?} {:.2} x {:.2} at ({:.2}, {:.2}) r {:.2} pts {}", f.name, c.kind, x, z, f.origin.x, f.origin.z, c.radius(x, z), f.profile.as_ref().map(|p| p.points.len()).unwrap_or(0));
                }
            }
        };
        let w = |x: f32, z: f32| Vec3::new(x, 0.0, z);
        for (k, a, b) in [
            (CurveKind::Rectangle, w(-60.0, -10.0), w(-30.0, 10.0)),
            (CurveKind::Circle, w(-10.0, 0.0), w(0.0, 0.0)),
            (CurveKind::Ellipse, w(10.0, -8.0), w(40.0, 8.0)),
            (CurveKind::Polygon, w(60.0, 0.0), w(72.0, 0.0)),
            (CurveKind::Star, w(95.0, 0.0), w(107.0, 0.0)),
        ] {
            h.st.arm_curve(k);
            h.steps(1);
            let (pa, pb) = (h.screen_of(a), h.screen_of(b));
            h.drag(pa, pb, 8, false);
            h.steps(1);
            if k == CurveKind::Polygon {
                h.shot("zero-curves-1-drawing");
            }
            h.press(pb, false);
            h.steps(2);
        }
        say(&h, "drawn");
        h.shot("zero-curves-2-drawn");
        // settings: the rectangle's corners, a pentagon, a star of 6
        let ids: Vec<_> = h.st.doc.features.iter().map(|f| f.id).collect();
        h.st.edit("Corner radius", |d| {
            if let Some(c) = d.feature_mut(ids[0]).and_then(|f| f.curve.as_mut()) {
                c.corner = 4.0;
            }
        });
        h.st.edit("Sides", |d| {
            let f = d.feature_mut(ids[3]).unwrap();
            let (Some(mut c), nurbs_kernel::Prim::Path { x, z }) = (f.curve, f.prim) else { return };
            let r = c.radius(x, z);
            c.sides = 5;
            c.corner = 2.0;
            f.reshape_curve(c, r);
        });
        h.st.edit("Points", |d| {
            let f = d.feature_mut(ids[4]).unwrap();
            let (Some(mut c), nurbs_kernel::Prim::Path { x, z }) = (f.curve, f.prim) else { return };
            let r = c.radius(x, z);
            c.sides = 6;
            c.inner = 0.6;
            c.corner2 = 1.5;
            f.reshape_curve(c, r);
        });
        // the circle stretched: an ellipse
        h.st.edit("Size", |d| {
            if let Some(nurbs_kernel::Prim::Path { x, .. }) = d.feature_mut(ids[1]).map(|f| &mut f.prim) {
                *x = 26.0;
            }
        });
        h.steps(2);
        say(&h, "set");
        h.st.selection = vec![ids[3]];
        h.steps(3);
        h.shot("zero-curves-3-set");
    }

    if want("curves-bool") {
        // step 2 of the Curves set (Romain 20 nov. 8 h 08: "une soustraction
        // des 2"): a rectangle less two circles, kept live
        use nurbs_kernel::doc::{CurveKind, CurveOp};
        h.reset(Doc::default(), "Curves");
        h.st.camera.frame(Vec3::new(-35.0, 0.0, -22.0), Vec3::new(45.0, 5.0, 22.0));
        h.st.camera.pitch = 1.1;
        h.steps(2);
        let w = |x: f32, z: f32| Vec3::new(x, 0.0, z);
        for (k, a, b) in [(CurveKind::Rectangle, w(-25.0, -12.0), w(15.0, 12.0)), (CurveKind::Circle, w(15.0, 0.0), w(25.0, 0.0)), (CurveKind::Circle, w(-10.0, 0.0), w(-4.0, 0.0))] {
            h.st.arm_curve(k);
            h.steps(1);
            let (pa, pb) = (h.screen_of(a), h.screen_of(b));
            h.drag(pa, pb, 8, false);
            h.steps(1);
            h.press(pb, false);
            h.steps(2);
        }
        let ids: Vec<_> = h.st.doc.features.iter().map(|f| f.id).collect();
        // picked by clicks: the rectangle's left side, then Shift: the
        // circles' far sides
        h.click(h.screen_of(w(-25.0, 4.0)));
        h.hold(Modifiers::SHIFT);
        h.click(h.screen_of(w(25.0, 0.0)));
        h.click(h.screen_of(w(-4.0, 0.0)));
        h.hold(Modifiers::NONE);
        h.steps(3);
        eprintln!("  picked {:?} (curves {ids:?})", h.st.selection);
        h.shot("zero-curves-bool-1-picked");
        h.st.make_curve_bool(CurveOp::Subtract);
        h.settle();
        let b = *h.st.selection.first().unwrap();
        let say = |h: &Harness, what: &str| {
            let f = h.st.doc.feature(b).unwrap();
            let lines = h.st.curve_lines(f);
            let (lo, hi) = lines.iter().flatten().fold((glam::DVec3::splat(1e9), glam::DVec3::splat(-1e9)), |(a, c), p| (a.min(*p), c.max(*p)));
            eprintln!("  {what}: {} {:?} {} lines, x {:.2} to {:.2}, z {:.2} to {:.2}, errors {:?}", f.name, f.shape_bool.as_ref().map(|s| s.op), lines.len(), lo.x, hi.x, lo.z, hi.z, h.st.model.as_ref().map(|m| m.errors.clone()));
        };
        say(&h, "subtract");
        h.shot("zero-curves-bool-2-subtract");
        // a click again on its line: the curve under it (the small circle)
        h.click(h.screen_of(w(-4.0, 0.0)));
        eprintln!("  drilled into {:?}", h.st.selection);
        // moved: the result follows
        h.st.edit("Move", |d| {
            if let Some(f) = d.feature_mut(ids[2]) {
                f.origin.z += 4.0;
            }
        });
        h.settle();
        say(&h, "small circle moved");
        h.shot("zero-curves-bool-3-operand");
        for op in [CurveOp::Union, CurveOp::Intersect] {
            h.st.selection = vec![b];
            h.st.set_curve_bool_op(b, op);
            h.settle();
            say(&h, op.label());
            h.shot(&format!("zero-curves-bool-4-{}", op.label().to_lowercase()));
        }
        // the boolean moved with the gizmo: its curves go with it
        h.st.set_curve_bool_op(b, CurveOp::Subtract);
        h.st.selection = vec![b];
        h.st.gizmo = nurbs_app::state::GizmoMode::Move;
        h.steps(2);
        let c = h.st.pivot().expect("a gizmo").as_vec3();
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::X) - s0).normalized();
        let grab = s0 + dir * 55.0;
        let to = h.screen_of(c + Vec3::X * 20.0) - s0;
        h.drag(grab, grab + to, 10, true);
        h.settle();
        for id in &ids {
            let f = h.st.doc.feature(*id).unwrap();
            eprintln!("  after the move: {} at ({:.2}, {:.2})", f.name, f.origin.x, f.origin.z);
        }
        say(&h, "moved");
        h.shot("zero-curves-bool-5-moved");
        // deleted: its curves go too; undone
        h.st.delete_selected();
        eprintln!("  deleted: {} features left", h.st.doc.features.len());
        h.st.undo_doc();
        h.settle();
        eprintln!("  undone: {} features", h.st.doc.features.len());
    }

    if want("curves-extrude") {
        // step 3 of the Curves set: a Subtract pulled up beside a block
        // (Add), a circle drawn on the block's top pulled down (Carve), a
        // star pulled up then given more points
        use nurbs_kernel::doc::{CurveKind, CurveOp};
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 40.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        h.reset(d, "Curves");
        h.st.camera.frame(Vec3::new(-30.0, 0.0, -25.0), Vec3::new(95.0, 25.0, 25.0));
        h.steps(2);
        h.settle();
        let w = |x: f32, y: f32, z: f32| Vec3::new(x, y, z);
        let draw = |h: &mut Harness, k: CurveKind, a: Vec3, b: Vec3| -> nurbs_kernel::FeatureId {
            h.st.arm_curve(k);
            h.steps(1);
            let (pa, pb) = (h.screen_of(a), h.screen_of(b));
            h.drag(pa, pb, 8, false);
            h.steps(1);
            h.press(pb, false);
            h.steps(2);
            *h.st.selection.first().unwrap()
        };
        let pull = |h: &mut Harness, base: Vec3, up: Vec3, by: f32| {
            let s0 = h.screen_of(base);
            h.move_to(s0);
            h.hold(Modifiers::CTRL);
            h.key(egui::Key::E);
            h.hold(Modifiers::NONE);
            let to = h.screen_of(base + up * by);
            for i in 1..=8 {
                h.move_to(s0 + (to - s0) * (i as f32 / 8.0));
            }
            h.steps(2);
        };
        let r = draw(&mut h, CurveKind::Rectangle, w(35.0, 0.0, -12.0), w(65.0, 0.0, 12.0));
        let c = draw(&mut h, CurveKind::Circle, w(65.0, 0.0, 0.0), w(73.0, 0.0, 0.0));
        h.st.selection = vec![r, c];
        h.st.make_curve_bool(CurveOp::Subtract);
        let b = h.st.selection[0];
        h.settle();
        pull(&mut h, w(54.0, 0.0, 0.0), Vec3::Y, 15.0);
        h.settle();
        h.shot("zero-curves-extrude-1-pulling");
        h.click(h.st.view().project(w(54.0, 15.0, 0.0)).map(|p| pos2(p[0], p[1])).unwrap());
        h.settle();
        // the circle on the block's top, Carve, down 8
        h.st.mode = Op::Carve;
        let hole = draw(&mut h, CurveKind::Circle, w(0.0, 20.0, 0.0), w(8.0, 20.0, 0.0));
        h.settle();
        pull(&mut h, w(0.0, 20.0, 0.0), -Vec3::Y, 8.0);
        h.st.finish_curve_pull();
        h.settle();
        h.st.mode = Op::Add;
        // a star pulled 6 up, then 7 points
        // with the Extrude tool (no Extrude of its own on a curve, 20 nov.
        // 9 h 25): a press on its line, dragged up
        let star = draw(&mut h, CurveKind::Star, w(95.0, 0.0, 0.0), w(107.0, 0.0, 0.0));
        h.st.selection.clear();
        h.st.arm_push(PushKind::Extrude, None);
        h.steps(2);
        let tip = h.st.curve_lines(h.st.doc.feature(star).unwrap()).concat().into_iter().max_by(|a, b| a.distance(DVec3::new(95.0, 0.0, 0.0)).total_cmp(&b.distance(DVec3::new(95.0, 0.0, 0.0)))).unwrap().as_vec3();
        let (s0, s1) = (h.screen_of(tip), h.screen_of(tip + Vec3::Y * 6.0));
        h.drag(s0, s1, 10, true);
        h.settle();
        eprintln!("  star by the Extrude tool: {:?} tool {:?}", h.st.doc.feature(star).map(|f| f.prim), h.st.tool);
        h.st.edit("Points", |d| {
            let f = d.feature_mut(star).unwrap();
            let (Some(mut c), nurbs_kernel::Prim::Profile { x, z, .. }) = (f.curve, f.prim) else { return };
            let r = c.radius(x, z);
            c.sides = 7;
            f.reshape_curve(c, r);
        });
        h.settle();
        for id in [b, hole, star] {
            let f = h.st.doc.feature(id).unwrap();
            eprintln!("  {} {:?} {:?} axis {:?} at {:?}", f.name, f.op, f.prim, f.axis(), f.origin);
        }
        eprintln!("  errors {:?}", h.st.model.as_ref().map(|m| m.errors.clone()));
        h.st.selection = vec![b];
        h.steps(3);
        h.shot("zero-curves-extrude-2-made");
        // the circle of the Subtract grown: the solid follows
        h.st.edit("Radius", |d| {
            let f = d.feature_mut(c).unwrap();
            let (Some(cv), nurbs_kernel::Prim::Path { x, z }) = (f.curve, f.prim) else { return };
            let _ = (x, z);
            f.reshape_curve(cv, 10.0);
        });
        h.settle();
        h.st.selection = vec![hole];
        h.steps(3);
        h.shot("zero-curves-extrude-3-live");
        h.st.selection.clear();
        h.move_to(pos2(1500.0, 120.0));
        h.steps(3);
        h.shot("zero-curves-extrude-4-plain");
    }

    if want("pivot-d") {
        // Romain (20 nov. 7 h 50): D held + click puts the pivot on a
        // point, the move then carries that point onto the points
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        let b = d.add(Op::Add, Prim::Box { x: 10.0, y: 20.0, z: 30.0 }, glam::DVec3::new(69.63, 0.0, 0.0), glam::DQuat::IDENTITY);
        h.reset(d, "Cube");
        h.st.camera.frame(Vec3::new(-25.0, 0.0, -20.0), Vec3::new(80.0, 25.0, 20.0));
        h.steps(2);
        h.settle();
        let arrow = |h: &mut Harness, axis: Vec3, by: f32, name: &str| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + axis) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let to = h.screen_of(c + axis * by) - s0;
            h.drag(grab, grab + to, 10, false);
            h.steps(3);
            eprintln!("  snapped {:?}", h.st.snap_shown.as_ref().map(|s| (s.kind, s.pos, s.source)));
            h.shot(name);
            h.press(grab + to, false);
            h.steps(2);
            h.settle();
        };
        // Object mode: the small block, its pivot on its top front -X
        // corner, along -X onto the big one's top front +X corner
        h.click(h.screen_of(Vec3::new(69.63, 20.0, 0.0)));
        h.key_hold(egui::Key::D, true);
        h.move_to(h.screen_of(Vec3::new(64.63, 20.0, 15.0)) + egui::vec2(3.0, 2.0));
        h.steps(2);
        h.shot("zero-pivot-d-1-hover");
        h.click(h.screen_of(Vec3::new(64.63, 20.0, 15.0)) + egui::vec2(3.0, 2.0));
        h.key_hold(egui::Key::D, false);
        h.steps(2);
        eprintln!("  pivot {:?} custom {}", h.st.pivot(), h.st.custom_pivot_on());
        h.shot("zero-pivot-d-2-set");
        arrow(&mut h, Vec3::X, -47.0, "zero-pivot-d-3-move");
        eprintln!("  block at x {:?} (want 25), pivot {:?}", h.st.doc.feature(b).map(|f| f.origin.x), h.st.pivot());
        // Face mode: the small block's top, its pivot on its top front +X
        // corner, down along Y onto the middle of the vertical edge below
        // it (y 10)
        h.key(egui::Key::Escape);
        h.key(egui::Key::F11);
        h.steps(30);
        h.click(h.screen_of(Vec3::new(25.0, 20.0, 0.0)));
        eprintln!("  faces {:?}", h.st.face_sel.iter().map(|r| r.tag).collect::<Vec<_>>());
        h.key_hold(egui::Key::D, true);
        // 15 points off the corner: the pivot jumps onto it
        h.click(h.screen_of(Vec3::new(30.0, 20.0, 15.0)) + egui::vec2(12.0, 9.0));
        h.key_hold(egui::Key::D, false);
        eprintln!("  pivot {:?} custom {}", h.st.pivot(), h.st.custom_pivot_on());
        arrow(&mut h, Vec3::Y, -10.5, "zero-pivot-d-4-face");
        eprintln!(
            "  face moved by {:?} (want y -10), pivot {:?} custom {}, errors {:?}",
            h.st.doc.features.last().and_then(|f| f.tweak.as_ref()).map(|t| t.delta),
            h.st.pivot(),
            h.st.custom_pivot_on(),
            h.st.model.as_ref().map(|m| m.errors.clone())
        );
    }

    if want("knife-diag") {
        // Romain's flank (20 nov.): a block with filleted top edges, a
        // diagonal knife cut from the flank's top corner; the cut picked in
        // Edge mode and deleted; a vertical cut moved along X
        use nurbs_kernel::{FeatureId, Knife, KnifePoint};
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 60.0, y: 40.0, z: 27.4 }, glam::DVec3::ZERO, glam::DQuat::IDENTITY);
        let t = |f: FeatureId, sub: u16| FaceTag { feature: f, sub }.pack();
        let r = d.add_round(6.6, false, vec![EdgeRef { faces: [t(b, 2), t(b, 4)], at: glam::DVec3::new(0.0, 40.0, 13.7) }, EdgeRef { faces: [t(b, 2), t(b, 5)], at: glam::DVec3::new(0.0, 40.0, -13.7) }]);
        let kx = |faces: [i64; 2], at: glam::DVec3| KnifePoint { edge: EdgeRef { faces, at }, f: (30.0 - at.x.abs()) / 60.0, at };
        d.add_knife(Knife { pts: vec![kx([t(b, 4), t(r, 0)], glam::DVec3::new(-30.0, 33.4, 13.7)), kx([t(b, 4), t(b, 3)], glam::DVec3::new(5.0, 0.0, 13.7))], segs: vec![[0, 1]], remove_faces: vec![], remove_edges: vec![], fill: vec![] }, "Knife");
        h.reset(d, "Flank");
        h.st.camera.frame(Vec3::new(-32.0, 0.0, -15.0), Vec3::new(32.0, 42.0, 15.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::F10);
        for at in [Vec3::new(-12.5, 16.7, 13.7), Vec3::new(-20.0, 26.2, 13.7), Vec3::new(0.0, 4.8, 13.7)] {
            let p = h.screen_of(at);
            let e = h.st.pick_edge([p.x, p.y]);
            h.click(p);
            h.steps(2);
            eprintln!("  click at {at:?}: pick {:?} ref {:?}, picked {}", e, e.and_then(|i| h.st.edge_ref(i)).map(|r| r.faces), h.st.edge_sel.len());
        }
        h.shot("zero-knife-diag-1-picked");
        h.key(egui::Key::Delete);
        h.settle();
        eprintln!("  deleted: steps {:?} errors {:?}", h.st.doc.features.iter().map(|f| f.name.clone()).collect::<Vec<_>>(), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.shot("zero-knife-diag-2-deleted");
    }

    if want("comp-delete") {
        // Del on picked components (19 nov. 23 h 22): a knife line taken
        // out (its two faces one again), a face taken out (a hole)
        let say = |h: &Harness, what: &str| {
            let steps: Vec<String> = h.st.doc.features.iter().map(|f| f.name.clone()).collect();
            eprintln!("  {what}: steps {:?} faces {} errors {:?}", steps, h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        };
        h.reset(test_part(), "Test part");
        h.settle();
        say(&h, "part");
        h.key(egui::Key::S);
        h.hold(Modifiers::CTRL);
        let c2 = h.screen_of(Vec3::new(-15.0, 0.6, 15.0));
        h.move_to(c2);
        h.steps(2);
        h.click(c2);
        h.settle();
        h.hold(Modifiers::NONE);
        say(&h, "face cut");
        h.key(egui::Key::Escape);
        h.key(egui::Key::F10);
        h.click(h.screen_of(Vec3::new(-15.0, 10.0, 15.0)));
        h.steps(2);
        eprintln!("  edges picked {}", h.st.edge_sel.len());
        h.key(egui::Key::Delete);
        h.settle();
        say(&h, "edge deleted");
        h.key(egui::Key::F11);
        h.click(h.screen_of(Vec3::new(10.0, 10.0, 15.0)));
        h.steps(2);
        eprintln!("  faces picked {}", h.st.face_sel.len());
        h.key(egui::Key::Delete);
        h.settle();
        say(&h, "face deleted");
        h.shot("zero-comp-delete");
        // a cube's edge: its faces are not on one surface
        h.key(egui::Key::F10);
        h.click(h.screen_of(Vec3::new(20.0, 10.0, -15.0)));
        h.steps(2);
        h.key(egui::Key::Delete);
        h.settle();
        say(&h, "corner edge");
    }

    if want("comp-bend") {
        // a face of more than four sides bent by a vertex move (19 nov.): a
        // cube's top front edge chamfered (its +X side a pentagon), the
        // bottom front corner of that side pulled out with the gizmo; then
        // an L sketch's outer top corner raised (its top: six sides)
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        let say = |h: &Harness| eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        let mut d = Doc::default();
        let c = d.add(Op::Add, Prim::Box { x: 20.0, y: 20.0, z: 20.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let t = |sub: u16| FaceTag { feature: c, sub }.pack();
        d.add_round(4.0, true, vec![EdgeRef { faces: [t(2), t(4)], at: DVec3::new(0.0, 20.0, 10.0) }]);
        h.reset(d, "Chamfered cube");
        h.st.camera.frame(Vec3::new(-12.0, 0.0, -12.0), Vec3::new(16.0, 22.0, 14.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num2);
        let corner = h.screen_of(Vec3::new(10.0, 0.0, 10.0));
        h.click(corner);
        h.steps(2);
        h.shot("zero-comp-bend-1-picked");
        pull(&mut h, 0, 5.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-comp-bend-2-pentagon");
        // from its side: the bent face
        h.st.camera.orbit(-260.0, 40.0);
        h.st.camera.frame(Vec3::new(-12.0, 0.0, -12.0), Vec3::new(16.0, 22.0, 14.0));
        h.steps(2);
        h.settle();
        h.shot("zero-comp-bend-2b-pentagon-side");
        let mut d = Doc::default();
        let l = d.add(Op::Add, Prim::Profile { x: 30.0, y: 10.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.feature_mut(l).unwrap().profile = Some(nurbs_kernel::doc::Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, -0.2], [-0.2, -0.2], [-0.2, 0.5], [-0.5, 0.5]], smooth: vec![false; 6], corner: vec![], tension: vec![], open: false, spline: false });
        h.reset(d, "L sketch");
        h.st.camera.frame(Vec3::new(-16.0, 0.0, -16.0), Vec3::new(16.0, 16.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num2);
        let corner = h.screen_of(Vec3::new(15.0, 10.0, -15.0));
        h.click(corner);
        h.steps(2);
        pull(&mut h, 1, 6.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.st.camera.orbit(0.0, -120.0);
        h.st.camera.frame(Vec3::new(-16.0, 0.0, -16.0), Vec3::new(16.0, 16.0, 16.0));
        h.steps(2);
        h.settle();
        h.shot("zero-comp-bend-3-sketch-top");
    }
    if want("comp-tilt") {
        // a face with a hole, a boss or a pocket tilted by an edge move (19
        // nov.): their walls run on to the new plane. The test part's top
        // left (the hole) raised on its -X edge; a block with a boss and a
        // square pocket raised on its +X edge, then lowered
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        let say = |h: &Harness| eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.reset(test_part(), "Test part");
        h.st.camera.frame(Vec3::new(-22.0, 0.0, -16.0), Vec3::new(22.0, 30.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let edge = h.screen_of(Vec3::new(-20.0, 20.0, 6.0));
        h.click(edge);
        h.steps(2);
        h.shot("zero-comp-tilt-1-picked");
        pull(&mut h, 1, 6.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-comp-tilt-2-hole");
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add(Op::Add, Prim::Cylinder { radius: 6.0, height: 8.0 }, DVec3::new(-9.0, 20.0, 0.0), DQuat::IDENTITY);
        d.add(Op::Carve, Prim::Box { x: 10.0, y: 6.0, z: 12.0 }, DVec3::new(9.0, 14.0, 0.0), DQuat::IDENTITY);
        let _ = b;
        h.reset(d, "Boss and pocket");
        h.st.camera.frame(Vec3::new(-22.0, 0.0, -16.0), Vec3::new(22.0, 30.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let edge = h.screen_of(Vec3::new(20.0, 20.0, 6.0));
        h.click(edge);
        h.steps(2);
        pull(&mut h, 1, 6.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-comp-tilt-3-boss-pocket");
        h.st.undo_doc();
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let edge = h.screen_of(Vec3::new(20.0, 20.0, 6.0));
        h.click(edge);
        h.steps(2);
        pull(&mut h, 1, -3.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-comp-tilt-4-lowered");
    }
    if want("edge-round") {
        // Romain 25 nov., 7 h 24: "il faut grandement travailler le
        // déplacement de component… améliorer en mode edge où c'est encore
        // refusé parfois": a round face closed on itself (a hole's wall, a
        // boss's side) follows an edge moved aside now. The test part: the
        // hole's top rim pulled 3 along Z, the boss's top rim 3 along -X
        // (it leans), then a lone cylinder's top rim 6 along X
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        let say = |h: &Harness, what: &str| eprintln!("  {what}: faces {} errors {:?} toast {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()), h.st.toast.as_ref().map(|t| t.text.clone()));
        h.reset(test_part(), "Test part");
        h.st.camera.frame(Vec3::new(-22.0, 0.0, -16.0), Vec3::new(22.0, 30.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let rim = h.screen_of(Vec3::new(-10.0, 20.0, 5.0));
        h.click(rim);
        h.steps(2);
        h.shot("zero-edge-round-1-hole-rim");
        pull(&mut h, 2, 3.0);
        say(&h, "hole's rim +Z 3");
        h.key(egui::Key::Escape);
        h.steps(2);
        h.shot("zero-edge-round-2-hole-moved");
        h.key(egui::Key::Num3);
        let rim = h.screen_of(Vec3::new(10.0, 30.0, 7.0));
        h.click(rim);
        h.steps(2);
        pull(&mut h, 0, -3.0);
        say(&h, "boss's rim -X 3");
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-edge-round-3-boss-leans");
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Cylinder { radius: 8.0, height: 25.0 }, DVec3::ZERO, DQuat::IDENTITY);
        h.reset(d, "Cylinder");
        h.st.camera.frame(Vec3::new(-16.0, 0.0, -16.0), Vec3::new(22.0, 28.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let rim = h.screen_of(Vec3::new(0.0, 25.0, 8.0));
        h.click(rim);
        h.steps(2);
        pull(&mut h, 0, 6.0);
        say(&h, "cylinder's top rim +X 6");
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-edge-round-4-cylinder");
    }

    if want("bend") {
        // the move made as Maya does (23 nov., 20 h 03: "revoir l'algo de
        // déplacement de composant de zéro"): every face round what moves
        // follows, bent when it has to. A block's top corner with a hole in
        // the top raised 8 (refused until then: "cannot bend"), then a
        // second corner, then a box's side face with a hole pushed out
        // past its neighbours' corners
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        let say = |h: &Harness| eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        let mut d = Doc::default();
        d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, DVec3::new(-5.0, -5.0, 0.0), DQuat::IDENTITY);
        h.reset(d, "Block with a hole");
        h.st.camera.frame(Vec3::new(-22.0, 0.0, -16.0), Vec3::new(22.0, 30.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num2);
        let corner = h.screen_of(Vec3::new(20.0, 20.0, 15.0));
        h.click(corner);
        h.steps(2);
        h.shot("zero-bend-1-picked");
        pull(&mut h, 1, 8.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-bend-2-corner-up");
        h.key(egui::Key::Num2);
        let corner = h.screen_of(Vec3::new(-20.0, 20.0, -15.0));
        h.click(corner);
        h.steps(2);
        pull(&mut h, 1, -6.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-bend-3-two-corners");
        // the hole's wall at the moved top: still a cylinder, cut by the
        // bent top
        h.st.undo_doc();
        h.st.undo_doc();
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let edge = h.screen_of(Vec3::new(20.0, 20.0, 0.0));
        h.click(edge);
        h.steps(2);
        pull(&mut h, 0, 8.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-bend-4-edge-out");
    }
    if want("comp-fillet") {
        // a face moved where fillets made before run along it (19 nov.):
        // moved before them, they made again. A block with its top edges
        // filleted (tension 0.7): the top pulled up; then a block with a
        // hole whose mouth is chamfered, its top tilted by an edge
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        let say = |h: &Harness| eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let t = |sub: u16| FaceTag { feature: b, sub }.pack();
        let r = d.add_round(5.0, false, vec![
            EdgeRef { faces: [t(2), t(0)], at: DVec3::new(20.0, 20.0, 0.0) },
            EdgeRef { faces: [t(2), t(1)], at: DVec3::new(-20.0, 20.0, 0.0) },
            EdgeRef { faces: [t(2), t(4)], at: DVec3::new(0.0, 20.0, 15.0) },
            EdgeRef { faces: [t(2), t(5)], at: DVec3::new(0.0, 20.0, -15.0) },
        ]);
        d.feature_mut(r).unwrap().round.as_mut().unwrap().tension = 0.7;
        h.reset(d, "Filleted block");
        h.st.camera.frame(Vec3::new(-22.0, 0.0, -16.0), Vec3::new(22.0, 30.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num4);
        let top = h.screen_of(Vec3::new(2.0, 20.0, 2.0));
        h.click(top);
        h.steps(2);
        h.shot("zero-comp-fillet-1-picked");
        pull(&mut h, 1, 8.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-comp-fillet-2-top-up");
        let mut d = Doc::default();
        let b = d.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let hole = d.add(Op::Carve, Prim::Cylinder { radius: 5.0, height: 30.0 }, DVec3::new(-5.0, -5.0, 0.0), DQuat::IDENTITY);
        let t = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
        d.add_round(1.5, true, vec![EdgeRef { faces: [t(b, 2), t(hole, 0)], at: DVec3::new(0.0, 20.0, 0.0) }]);
        h.reset(d, "Chamfered hole");
        h.st.camera.frame(Vec3::new(-22.0, 0.0, -16.0), Vec3::new(22.0, 30.0, 16.0));
        h.steps(2);
        h.settle();
        h.key(egui::Key::Num3);
        let edge = h.screen_of(Vec3::new(6.0, 20.0, 15.0));
        h.click(edge);
        h.steps(2);
        pull(&mut h, 1, 6.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.st.select(None, false);
        h.steps(2);
        h.shot("zero-comp-fillet-3-chamfered-hole");
    }
    if want("comp-curved") {
        // a flat face moved along its normal with curved faces round it:
        // the boss's top up (its side follows), the block's top up and
        // down (the hole's wall, the boss's side, the slot's wall follow)
        h.reset(test_part(), "Test part");
        let pull = |h: &mut Harness, axis: usize, mm: f32| {
            let c = h.st.pivot().expect("a gizmo").as_vec3();
            let s0 = h.screen_of(c);
            let dir = (h.screen_of(c + Vec3::AXES[axis]) - s0).normalized();
            let grab = s0 + dir * 55.0;
            let by = h.screen_of(c + Vec3::AXES[axis] * mm) - s0;
            h.drag(grab, grab + by, 10, true);
            h.settle();
        };
        let say = |h: &Harness| eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        h.key(egui::Key::Num4);
        let top = h.screen_of(Vec3::new(10.0, 30.0, 2.0));
        h.click(top);
        h.steps(2);
        h.shot("zero-comp-curved-1-picked");
        pull(&mut h, 1, 6.0);
        say(&h);
        h.shot("zero-comp-curved-2-boss-up");
        h.key(egui::Key::Escape);
        let left = h.screen_of(Vec3::new(-15.0, 20.0, 8.0));
        h.click(left);
        h.steps(2);
        pull(&mut h, 1, 4.0);
        say(&h);
        h.shot("zero-comp-curved-3-top-up");
        h.key(egui::Key::Escape);
        let right = h.screen_of(Vec3::new(17.0, 20.0, 10.0));
        h.click(right);
        h.steps(2);
        pull(&mut h, 1, -3.0);
        say(&h);
        h.key(egui::Key::Escape);
        h.shot("zero-comp-curved-4-top-down");
        let made = h.st.doc.features.iter().filter_map(|f| f.tweak.as_ref().map(|t| (f.name.clone(), t.delta))).collect::<Vec<_>>();
        eprintln!("  moves {made:?}");
    }

    if want("knife-curved") {
        // the Knife across the boss's round side: top circle to foot
        // circle, twice (each its own cut); the line follows the side
        h.reset(test_part(), "Test part");
        h.key(egui::Key::K);
        let on = |y: f32, a: f32| Vec3::new(10.0 + 7.0 * a.to_radians().cos(), y, 7.0 * a.to_radians().sin());
        for (a, b) in [(150.0, 95.0), (75.0, 20.0)] {
            let p = h.screen_of(on(30.0, a));
            h.move_to(p);
            h.steps(2);
            h.click(p);
            h.settle();
            let q = h.screen_of(on(20.0, b));
            h.move_to(q);
            h.steps(2);
            if a == 150.0 {
                h.shot("zero-knife-curved-1-line");
            }
            h.click(q);
            h.settle();
            h.key(egui::Key::Enter);
            h.settle();
        }
        eprintln!("  faces {} errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()).unwrap_or(0), h.st.model.as_ref().map(|m| m.errors.clone()));
        for f in h.st.doc.features.iter().filter(|f| f.cut.is_some()) {
            let k = f.cut.as_ref().unwrap();
            eprintln!("  {} {} points {:?} lines", f.name, k.pts.len(), k.segs);
        }
        h.key(egui::Key::Escape);
        h.shot("zero-knife-curved-2-done");
        // Face mode: the piece between the two lines picked
        h.key(egui::Key::Num4);
        let m = h.screen_of(on(25.0, 85.0));
        h.move_to(m);
        h.steps(2);
        h.click(m);
        h.settle();
        h.shot("zero-knife-curved-3-piece");
    }

    if want("snap") {
        // snapping to the part's points of interest, Plasticity style
        h.reset(test_part(), "Test part");
        let say = |h: &Harness, what: &str| {
            let s = h.st.snap_shown.as_ref().map(|s| format!("{:?} at {:.2?}", s.kind, s.pos.to_array()));
            eprintln!("  {what}: {}", s.unwrap_or_else(|| "nothing".into()));
        };
        eprintln!("  {} points of interest", h.st.snaps.len());
        // the Box tool armed, the pointer near the block's top corner
        h.st.tool = Tool::Create(PrimKind::Box);
        let corner = h.screen_of(Vec3::new(20.0, 20.0, 15.0)) + egui::vec2(4.0, -3.0);
        h.move_to(corner);
        h.steps(2);
        h.shot("snap/snap-1-corner");
        // near the boss's top centre
        let top = h.screen_of(Vec3::new(10.0, 30.0, 0.0)) + egui::vec2(-5.0, 4.0);
        h.move_to(top);
        h.steps(2);
        h.shot("snap/snap-2-center");
        // on the ground in front of the block, lined up with its corner
        let ahead = h.screen_of(Vec3::new(20.3, 0.0, 24.0));
        h.move_to(ahead);
        h.steps(2);
        h.shot("snap/snap-3-aligned");
        say(&h, "aligned");
        // a cylinder from the boss's centre, its radius to the boss's edge
        h.st.tool = Tool::Create(PrimKind::Cylinder);
        let rim = h.screen_of(Vec3::new(17.0, 30.0, 0.0));
        h.drag(top, rim, 10, false);
        h.steps(2);
        say(&h, "radius");
        h.shot("snap/snap-4-radius");
        h.press(rim, false);
        h.step();
        let up = h.screen_of(Vec3::new(10.0, 38.0, 0.0));
        h.move_to(up);
        h.settle();
        h.click(up);
        h.settle();
        let f = h.st.doc.features.last().unwrap();
        eprintln!("  new cylinder {:?} at {:.3?}", f.prim, f.origin.to_array());
        // a box on the ground beside the block, as high as the block
        h.st.tool = Tool::Create(PrimKind::Box);
        let (a, b) = (h.screen_of(Vec3::new(26.0, 0.0, -10.0)), h.screen_of(Vec3::new(36.0, 0.0, 6.0)));
        h.drag(a, b, 10, true);
        h.steps(2);
        let to = h.screen_of(Vec3::new(20.0, 20.0, -15.0)) + egui::vec2(3.0, 3.0);
        h.move_to(to);
        h.settle();
        say(&h, "height");
        h.shot("snap/snap-5-height");
        h.click(to);
        h.settle();
        let f = h.st.doc.features.last().unwrap();
        eprintln!("  new box {:?} at {:.3?}", f.prim, f.origin.to_array());
        // the boss moved along X onto the hole's axis
        h.st.tool = Tool::Select;
        let boss = h.screen_of(Vec3::new(10.0, 25.0, 6.9));
        h.click(boss);
        h.steps(2);
        let pivot = h.st.pivot().unwrap();
        let v = h.st.view();
        let k = v.pixel_size_at((pivot.as_vec3() - v.eye).length()) * 78.0;
        let tip = h.screen_of(pivot.as_vec3() + Vec3::X * k * 0.7);
        let hole = h.screen_of(Vec3::new(-10.0, 20.0, 0.0)) + egui::vec2(3.0, 2.0);
        h.drag(tip, hole, 12, false);
        h.settle();
        say(&h, "move");
        h.shot("snap/snap-6-move");
        h.press(hole, false);
        h.settle();
        let f = h.st.doc.features.iter().find(|f| f.name == "Boss").unwrap();
        eprintln!("  boss now at {:.3?}", f.origin.to_array());
        h.st.selection.clear();
        h.steps(2);
        h.shot("snap/snap-7-done");
    }
}

/// The three tabs (Romain, 20 nov.: Forme, Sculpt, Poly) in one scene: the
/// test part in Forme, a clay sphere sculpted on top of it, a Poly cube
/// beside it extruded, inset and cut by an edge loop.
/// The SDF tab (Romain 20 nov., 23 h 47: the SDF engine back, green): a
/// cube, a sphere blended on it and moved by the gizmo (live), a cylinder
/// carved through, a capsule and a torus, sizes and fillet from the window.
/// The SDF tab's Cube face by face and edge by edge (Romain 7 Dec., 21 h 44,
/// after the mock-up): Face mode, the top's arrow up then its square in,
/// the front pulled out; Edge mode, an edge bevelled by its dot, another
/// chamfered with Ctrl; back in Object mode, raymarched too.
/// The SDF Cylinder's faces and rims (Romain 8 Dec.): the top's arrow,
/// its square (a cone), the side's arrow (the radius), the top rim
/// bevelled by its dot; the Sub Outliner's eyes and the docked strip.
fn sdf_cyl(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF cylinder");
    h.key(Key::F4);
    h.steps(3);
    h.key(Key::B);
    h.st.sdf_settle();
    h.key(Key::C);
    h.st.sdf_settle();
    h.steps(2);
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 2.4;
    // the part low in the view: the docked strip sits over its middle top
    h.st.camera.target.y += 14.0;
    h.steps(3);
    h.shot("sdf-cyl-00-object");
    let handle = |h: &Harness, k: Handle| h.st.sdf_part_handles().into_iter().find(|x| x.0 == k).map(|x| (x.1.as_vec3(), x.2.as_vec3()));
    let world = |h: &Harness, v: Vec3| {
        let (_, _, _, _, m) = h.st.sdf_cyl().unwrap();
        m.transform_point3(v)
    };
    let log = |h: &Harness, what: &str| {
        if let Some((_, _, sh, xf, _)) = h.st.sdf_cyl() {
            eprintln!("{what}: size {:?} taper {:.3} edges {:?} pos {:?}", sh.size, sh.taper, (0..2).map(|k| sh.edge_radius(k)).collect::<Vec<_>>(), xf.pos);
        }
    };
    log(h, "made");
    h.key_now(Key::Num3);
    h.steps(2);
    let (_, _, sh, _, _) = h.st.sdf_cyl().unwrap();
    let top = h.screen_of(world(h, Vec3::new(2.0, sh.size.y, 2.0)));
    h.move_to(top);
    h.steps(2);
    h.shot("sdf-cyl-01-top-hover");
    h.click(top);
    h.steps(2);
    eprintln!("face picked: {:?}", h.st.sdf_face());
    h.shot("sdf-cyl-02-top");
    let (a, b) = handle(h, Handle::SdfMove).expect("the top's arrow");
    let grab = a + (b - a) * 0.7;
    let up = (b - a).normalize();
    let (pg, pt) = (h.screen_of(grab), h.screen_of(grab + up * 6.0));
    h.drag(pg, pt, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    log(h, "top up");
    h.shot("sdf-cyl-03-top-moved");
    let (mid, sq) = handle(h, Handle::SdfScale).expect("the square");
    let (ps, pt) = (h.screen_of(sq), h.screen_of(mid + (sq - mid) * 0.5));
    h.drag(ps, pt, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    log(h, "top scaled");
    h.shot("sdf-cyl-04-cone");
    // the side: its arrow out 3 mm
    let (_, _, sh, _, _) = h.st.sdf_cyl().unwrap();
    let eye = h.st.view().eye;
    let (_, _, _, _, m) = h.st.sdf_cyl().unwrap();
    let le = m.inverse().transform_point3(eye);
    let d = Vec3::new(le.x, 0.0, le.z).normalize();
    let side = h.screen_of(world(h, d * nurbs_app::sdf_cyl::radius_at(&sh, -sh.size.y * 0.5) * 0.98 - Vec3::Y * sh.size.y * 0.5));
    h.click(side);
    h.steps(2);
    eprintln!("face picked: {:?}", h.st.sdf_face());
    let (a, b) = handle(h, Handle::SdfMove).expect("the side's arrow");
    let grab = a + (b - a) * 0.7;
    let out = (b - a).normalize();
    let (pg, pt) = (h.screen_of(grab), h.screen_of(grab + out * 3.0));
    h.drag(pg, pt, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    log(h, "side out");
    h.shot("sdf-cyl-05-side");
    // Edge mode: the top rim hovered, its dot dragged in
    h.key_now(Key::Num2);
    h.steps(2);
    let (_, _, sh, _, m) = h.st.sdf_cyl().unwrap();
    let le = m.inverse().transform_point3(h.st.view().eye);
    let (at, inward) = nurbs_app::sdf_cyl::rim_dot(&sh, 0, le);
    let pa = h.screen_of(m.transform_point3(at));
    h.move_to(pa);
    h.steps(2);
    h.shot("sdf-cyl-06-rim-hover");
    let pt = h.screen_of(m.transform_point3(at + inward * 2.5));
    h.drag(pa, pt, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    log(h, "top rim");
    h.shot("sdf-cyl-07-rim-bevel");
    // the bottom rim chamfered from its window's values
    let (at, _) = nurbs_app::sdf_cyl::rim_dot(&sh, 1, le);
    h.click(h.screen_of(m.transform_point3(at)));
    h.steps(2);
    eprintln!("rim picked: {:?}", h.st.sdf_edge());
    h.st.sdf_cyl_edit("Chamfer rim", false, |s, _| s.set_edge(1, -1.5));
    h.st.sdf_settle();
    h.steps(2);
    log(h, "bottom rim");
    h.shot("sdf-cyl-08-chamfer");
    h.hold(Modifiers::CTRL);
    h.key_now(Key::Z);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    log(h, "undone");
    h.hold(Modifiers::CTRL);
    h.key_now(Key::Y);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    // Object mode: the Sub Outliner (eyes) by the object's row, the strip
    // centred; the Cube hidden by its eye
    h.key_now(Key::Num4);
    h.steps(3);
    h.shot("sdf-cyl-09-object");
    let cube = h.st.sdf_sel.map(|(f, _)| f).and_then(|f| h.st.doc.feature(f).and_then(nurbs_app::sdf::scene_of).map(|s| (f, nurbs_app::sdf::shapes(s)[0])));
    if let Some((f, n)) = cube {
        let it = nurbs_app::common::Item::Shape(f, n);
        if let Some(r) = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new(("item-rect", it)))) {
            h.click(egui::pos2(r.max.x - 18.0, r.center().y));
            h.st.sdf_settle();
            h.steps(3);
            eprintln!("cube on after its eye: {}", h.st.item_on(it));
        } else {
            eprintln!("no row for the cube");
        }
    }
    h.shot("sdf-cyl-10-eye");
}

/// Shapes drawn on the scan in the SDF tab (Romain 8 Dec.): a Cylinder
/// dragged on the receiver's flank, a Cube on the grip, a Sphere carved.
fn sdf_scan(h: &mut Harness) {
    use egui::Key;
    let path = std::env::var("FORME_REF").unwrap_or_else(|_| "/mnt/project-files/GUN_A_ORIGIN.obj".into());
    if !std::path::Path::new(&path).exists() {
        eprintln!("sdf-scan: no {path}");
        return;
    }
    let mut d = Doc::default();
    d.reference = Some(nurbs_kernel::RefMesh { path: path.clone() });
    h.reset(d, "SDF on scan");
    h.step();
    let end = Instant::now() + Duration::from_secs(180);
    while h.st.ref_busy() && Instant::now() < end {
        h.step();
        std::thread::sleep(Duration::from_millis(20));
    }
    h.settle();
    h.st.toast = None;
    h.key(Key::F4);
    h.steps(3);
    let refm = h.st.reference.clone().expect("reference");
    let side = |x: f64, y: f64| -> Vec3 { refm.hit(DVec3::new(x, y, 100.0), DVec3::new(0.0, 0.0, -1.0)).map(|q| q.0.as_vec3()).unwrap_or(Vec3::new(x as f32, y as f32, 12.0)) };
    h.st.camera.yaw = 0.45;
    h.st.camera.pitch = 0.3;
    h.st.camera.frame(Vec3::new(-40.0, 50.0, 0.0), Vec3::new(40.0, 110.0, 18.0));
    h.steps(2);
    h.key_now(Key::C);
    h.steps(2);
    let a = h.screen_of(side(-9.0, 84.0));
    std::thread::sleep(Duration::from_millis(100));
    h.move_to(a);
    h.steps(2);
    h.shot("sdf-scan-01-armed");
    let b = h.screen_of(side(-4.0, 84.0));
    h.press(a, true);
    for i in 1..=10 {
        h.move_to(a + (b - a) * (i as f32 / 10.0));
    }
    h.steps(1);
    h.shot("sdf-scan-02-drag");
    h.press(b, false);
    h.st.sdf_settle();
    h.steps(3);
    let pr = |h: &Harness, what: &str| {
        if let Some((f, n)) = h.st.sdf_picked() {
            let sc = nurbs_app::sdf::scene_of(f).unwrap();
            let nd = sc.node(n).unwrap();
            eprintln!("{what}: {} at {:?} rot {:?} size {:?}", nd.name, nurbs_app::sdf::node_world(f, sc, n).transform_point3(Vec3::ZERO), nd.transform.rot, nd.shape().map(|s| s.size));
        }
    };
    pr(h, "cylinder");
    h.shot("sdf-scan-03-cylinder");
    // a Cube on the grip, Esc, a Sphere carved where the click is
    h.key_now(Key::B);
    let a = h.screen_of(side(-20.0, 60.0));
    let b = h.screen_of(side(-15.0, 60.0));
    h.move_to(a);
    h.steps(1);
    h.drag(a, b, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    pr(h, "cube");
    h.key_now(Key::X);
    h.key_now(Key::O);
    let a = h.screen_of(side(12.0, 78.0));
    eprintln!("sphere click at {a:?}, armed {:?}", h.st.sdf_draw.as_ref().map(|d| d.kind));
    std::thread::sleep(Duration::from_millis(500));
    h.move_to(a);
    h.steps(2);
    h.click(a);
    h.st.sdf_settle();
    h.steps(2);
    pr(h, "sphere");
    h.key_now(Key::Escape);
    h.steps(2);
    h.shot("sdf-scan-04-three");
    h.st.camera.yaw += 0.7;
    h.steps(3);
    h.shot("sdf-scan-05-turned");
}

/// The SDF tab's common Mirror, Array, groups and outliner rows (Romain 12
/// Dec.): a Cube and a Cylinder in one object, the Cylinder mirrored by
/// Alt + M, repeated by Ctrl + Shift + D, its count pulled by the common
/// grip, a second object grouped with the first by Ctrl + G.
fn sdf_rep(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF repeat");
    h.key(Key::F4);
    h.steps(3);
    h.key(Key::B);
    h.st.sdf_settle();
    h.steps(2);
    h.key(Key::C);
    h.st.sdf_settle();
    h.steps(2);
    // the cylinder off to one side, so its mirror shows
    h.st.sdf_edit_node("Move", |n| n.transform.pos += Vec3::new(9.0, -6.0, 0.0));
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 2.4;
    h.steps(3);
    h.shot("sdf-rep-01-outliner");
    h.hold(Modifiers::ALT);
    h.key_now(Key::M);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(3);
    eprintln!("mirror: {:?}", h.st.sdf_mirror_axes());
    h.shot("sdf-rep-02-mirror");
    h.hold(Modifiers::CTRL | Modifiers::SHIFT);
    h.key_now(Key::D);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(3);
    let grips = h.st.array_grips();
    eprintln!("array grips: {}", grips.len());
    h.shot("sdf-rep-03-array");
    if let Some(g) = grips.iter().find(|g| matches!(g.handle, Handle::ArrayCount(_))) {
        let a = h.screen_of(g.at.as_vec3());
        let from = g.from.map(|f| h.screen_of(f.as_vec3())).unwrap_or(a - egui::vec2(40.0, 0.0));
        let dir = (a - from).normalized();
        h.move_to(a);
        h.steps(2);
        eprintln!("handle under the grip: {:?}", nurbs_app::viewport::handle_at(&h.st, a));
        h.drag(a, a + dir * 260.0, 16, false);
        eprintln!("drag live: {:?}", h.st.drag.as_ref().map(|d| d.handle));
        h.press(a + dir * 260.0, false);
        h.step();
        h.st.sdf_settle();
        h.steps(3);
        eprintln!("after the count grip: {:?}", h.st.sdf_rep_targets().first().and_then(|t| h.st.doc.feature(t.0).and_then(|f| nurbs_app::sdf::scene_of(f)).and_then(|s| s.node(t.1).map(|n| n.repeat.clone()))));
        h.shot("sdf-rep-04-count");
    }
    // a second object, both grouped
    h.key(Key::Escape);
    h.st.sdf_leave();
    h.st.selection.clear();
    h.st.sdf_sel = None;
    h.key(Key::O);
    h.st.sdf_settle();
    h.steps(2);
    let ids: Vec<_> = h.st.doc.features.iter().filter(|f| nurbs_app::sdf::is_sdf(f)).map(|f| f.id).collect();
    h.st.selection = ids.clone();
    h.st.sdf_sel = None;
    h.hold(Modifiers::CTRL);
    h.key_now(Key::G);
    h.hold(Modifiers::NONE);
    h.steps(3);
    eprintln!("groups: {:?}", h.st.doc.groups.iter().map(|g| g.members.len()).collect::<Vec<_>>());
    h.st.frame_current();
    h.settle();
    h.shot("sdf-rep-05-group");
}

/// A plate of 50 shapes (holes, bosses, ribs, rivets), each its own node.
fn perf_plate() -> forme_core::Scene {
    use forme_core::{CombineMode, NodeSpec, PrimKind, Shape};
    let sh = |k: PrimKind, s: Vec3, round: f32| {
        let mut x = Shape::new(k);
        x.size = s;
        x.round = round;
        x
    };
    let mut s = forme_core::Scene::new();
    let root = s.root;
    s.add(root, NodeSpec::shape("Plate", sh(PrimKind::Box, Vec3::new(60.0, 4.0, 40.0), 2.0)).at(Vec3::new(0.0, 4.0, 0.0)));
    for i in 0..5 {
        for j in 0..4 {
            let p = Vec3::new(-48.0 + i as f32 * 24.0, 4.0, -30.0 + j as f32 * 20.0);
            s.add(root, NodeSpec::shape("Hole", sh(PrimKind::Cylinder, Vec3::new(3.5, 8.0, 0.0), 0.0)).at(p).mode(CombineMode::Carve).blend(0.8));
        }
    }
    for i in 0..4 {
        for j in 0..3 {
            let p = Vec3::new(-36.0 + i as f32 * 24.0, 11.0, -20.0 + j as f32 * 20.0);
            s.add(root, NodeSpec::shape("Boss", sh(PrimKind::Cylinder, Vec3::new(5.0, 4.0, 0.0), 1.0)).at(p).blend(1.5));
        }
    }
    for k in 0..3 {
        s.add(root, NodeSpec::shape("Rib", sh(PrimKind::Box, Vec3::new(56.0, 2.0, 1.5), 0.5)).at(Vec3::new(0.0, 9.0, -10.0 + k as f32 * 20.0)).blend(1.0));
    }
    for i in 0..14 {
        let a = i as f32 / 14.0 * std::f32::consts::TAU;
        s.add(root, NodeSpec::shape("Rivet", sh(PrimKind::Sphere, Vec3::splat(1.6), 0.0)).at(Vec3::new(a.cos() * 56.0, 8.0, a.sin() * 36.0)).blend(0.6));
    }
    s
}

/// `sdf-perf`: the raymarcher timed. Forme SDF's grenade and a plate of 50
/// shapes, raymarched at 1:1 from four views: each view's frame time (the
/// GPU waited for; the least of 3) in sdf-perf.txt, its shot, and with
/// FORME_SDF_HEAT its count of field evaluations per pixel.
fn sdf_perf(h: &mut Harness) {
    let mut d = Doc::default();
    for (name, scene, at) in [("Grenade", forme_core::demo::grenade(), DVec3::new(-70.0, 0.0, 0.0)), ("Plate", perf_plate(), DVec3::new(50.0, 0.0, 0.0))] {
        let fid = d.add_mesh(nurbs_kernel::mesh::MeshKind::Sdf, &[], vec![], at, DQuat::IDENTITY, name);
        let f = d.feature_mut(fid).unwrap();
        f.origin = at;
        if let Some(m) = f.mesh.as_mut() {
            let mut model = nurbs_kernel::mesh::SdfModel::new();
            model.scene = scene;
            m.make_mut().sdf = Some(model);
        }
    }
    // FORME_SDF_NO_TILES / FORME_SDF_NO_BRICKS: without them, to compare
    nurbs_app::render::SDF_NO_TILES.store(std::env::var("FORME_SDF_NO_TILES").is_ok(), std::sync::atomic::Ordering::Relaxed);
    nurbs_app::render::SDF_NO_BRICKS.store(std::env::var("FORME_SDF_NO_BRICKS").is_ok(), std::sync::atomic::Ordering::Relaxed);
    h.reset(d, "SDF perf");
    h.key(egui::Key::F4);
    h.st.sdf_settle();
    h.steps(3);
    h.st.settings.sdf_raymarch = true;
    h.st.settings.sdf_ray_scale = std::env::var("FORME_SDF_RAY_SCALE").ok().and_then(|v| v.parse().ok()).unwrap_or(1);
    h.st.frame_all();
    h.settle();
    h.st.sdf_settle();
    h.steps(3);
    let all = (h.st.camera.target, h.st.camera.dist, h.st.camera.yaw, h.st.camera.pitch);
    let views: [(&str, Vec3, f32, f32, f32); 4] = [
        ("both", all.0, all.1, all.2, all.3),
        ("plate", Vec3::new(50.0, 8.0, 0.0), 120.0, 0.5, 0.6),
        ("grenade", Vec3::new(-70.0, 60.0, 0.0), 110.0, -0.4, 0.15),
        ("grazing", Vec3::new(50.0, 8.0, 0.0), 150.0, 0.2, 0.06),
    ];
    let mut log = String::new();
    for (name, target, dist, yaw, pitch) in views {
        h.st.camera.target = target;
        h.st.camera.dist = dist;
        h.st.camera.yaw = yaw;
        h.st.camera.pitch = pitch;
        h.steps(2);
        let ms = (0..3).map(|_| h.gpu_frame()).fold(f64::MAX, f64::min);
        let line = format!("{name:8} {ms:8.1} ms");
        eprintln!("{line}");
        log.push_str(&line);
        log.push('\n');
        h.shot(&format!("sdf-perf/{name}"));
        if std::env::var("FORME_SDF_HEAT").is_ok() {
            nurbs_app::render::SDF_HEAT.store(true, std::sync::atomic::Ordering::Relaxed);
            h.shot(&format!("sdf-perf/{name}-heat"));
            nurbs_app::render::SDF_HEAT.store(false, std::sync::atomic::Ordering::Relaxed);
        }
    }
    for f in h.st.doc.features.iter().filter(|f| nurbs_app::sdf::is_sdf(f)) {
        let b = h.st.bricks_of(f);
        let line = format!("{}: {}", f.name, b.map(|b| format!("grid {:?}, {} bricks of {} cells", b.dims, b.brick_count(), b.cells.len())).unwrap_or("no grid of bricks".into()));
        eprintln!("{line}");
        log.push_str(&line);
        log.push('\n');
    }
    std::fs::write(format!("{}/sdf-perf.txt", h.out), log).ok();
}

/// `sdf-stress`: a big asset in one SDF object (Romain 14 Dec.: "un gros
/// tank… est-ce que ça tient le coup… par rapport au nombre de SDF"):
/// `forme_core::demo::tank(n)` (`FORME_STRESS_N`, 400 by default), its
/// frames timed idle, hovered, entered with a shape picked, a shape's arrow
/// dragged, Ctrl + Z; the raymarch whole and close, by regions and by the
/// tiles' programs (`sdf-stress.txt`).
fn sdf_stress(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::state::Handle;
    let n: usize = std::env::var("FORME_STRESS_N").ok().and_then(|v| v.parse().ok()).unwrap_or(400);
    let mut d = Doc::default();
    let fid = d.add_mesh(nurbs_kernel::mesh::MeshKind::Sdf, &[], vec![], DVec3::ZERO, DQuat::IDENTITY, "Tank");
    if let Some(m) = d.feature_mut(fid).unwrap().mesh.as_mut() {
        let mut model = nurbs_kernel::mesh::SdfModel::new();
        model.scene = forme_core::demo::tank(n);
        m.make_mut().sdf = Some(model);
    }
    let mut log = String::new();
    let say = |log: &mut String, line: String| {
        eprintln!("{line}");
        log.push_str(&line);
        log.push('\n');
    };
    let t0 = Instant::now();
    h.reset(d, "SDF stress");
    h.key(Key::F4);
    h.st.sdf_settle();
    h.st.settings.sdf_raymarch = true;
    h.st.settings.sdf_ray_scale = 2;
    h.st.frame_all();
    h.settle();
    h.st.sdf_settle();
    h.steps(3);
    say(&mut log, format!("tank of {n} shapes: opened and meshed in {:.0} ms", t0.elapsed().as_secs_f64() * 1e3));
    let med = |mut v: Vec<[f64; 3]>| {
        let mut out = [0.0; 3];
        for k in 0..3 {
            v.sort_by(|a, b| a[k].total_cmp(&b[k]));
            out[k] = v[v.len() / 2][k];
        }
        out
    };
    let frames = |h: &mut Harness, k: usize| med((0..k).map(|_| h.frame_timed()).collect());
    let line = |what: &str, t: [f64; 3]| format!("{what:28} tick {:7.1}  ui {:7.1}  draw {:7.1} ms", t[0], t[1], t[2]);
    let framed = (h.st.camera.target, h.st.camera.dist, h.st.camera.yaw, h.st.camera.pitch);
    let t = frames(h, 9);
    say(&mut log, line("idle", t));
    h.shot("sdf-stress/01-whole");
    // hovered: the pointer on the hull
    let centre = h.screen_of(Vec3::new(0.0, 150.0, 0.0));
    h.move_to(centre);
    let t = frames(h, 9);
    say(&mut log, line("hovered", t));
    // entered by a double-click, a shape picked
    h.steps(40);
    h.press(centre, true);
    h.press(centre, false);
    h.steps(1);
    h.press(centre, true);
    h.press(centre, false);
    h.steps(3);
    say(&mut log, format!("double-click: picked {:?}", h.st.sdf_sel.map(|(_, n)| n)));
    let t = frames(h, 9);
    say(&mut log, line("a shape picked", t));
    h.shot("sdf-stress/02-picked");
    // W: its Y arrow pulled up, step by step
    h.key(Key::W);
    h.steps(2);
    if let Some(pivot) = h.st.pivot() {
        // the shape low in the view, clear of the docked window over its top
        h.st.camera.target = pivot.as_vec3() + Vec3::Y * h.st.camera.dist * 0.22;
        h.steps(2);
        let (a, b) = (h.screen_of(pivot.as_vec3()), h.screen_of(pivot.as_vec3() + Vec3::Y * 80.0));
        match find_handle(h, a, b, |x| x == Handle::Axis(1)) {
            Some(p) => {
                h.move_to(p);
                h.steps(2);
                h.press(p, true);
                h.step();
                let mut v = vec![];
                for k in 1..=10 {
                    // the frame that takes the move timed
                    h.pending.push(Event::PointerMoved(p - egui::vec2(0.0, 6.0 * k as f32)));
                    v.push(h.frame_timed());
                }
                h.press(p - egui::vec2(0.0, 60.0), false);
                let t = med(v);
                say(&mut log, line("drag step", t));
                let t1 = Instant::now();
                h.st.sdf_settle();
                say(&mut log, format!("{:28} {:.0} ms", "fine mesh after the drag", t1.elapsed().as_secs_f64() * 1e3));
                h.steps(2);
                h.shot("sdf-stress/03-dragged");
                h.hold(egui::Modifiers::CTRL);
                h.key(Key::Z);
                h.hold(egui::Modifiers::NONE);
                let t = h.frame_timed();
                say(&mut log, line("Ctrl + Z", t));
                h.st.sdf_settle();
            }
            None => say(&mut log, "no Y arrow found".into()),
        }
    }
    h.key(Key::Escape);
    h.st.sdf_leave();
    h.steps(3);
    // the raymarch: whole and close, by regions then by tiles
    let all = framed;
    let views: [(&str, Vec3, f32, f32, f32); 2] = [("whole", all.0, all.1, all.2, all.3), ("close", all.0, all.1 * 0.22, 0.6, 0.35)];
    for regions in [true, false] {
        nurbs_app::render::SDF_NO_REGIONS.store(!regions, std::sync::atomic::Ordering::Relaxed);
        // the objects uploaded again (the raymarch off and on)
        h.st.settings.sdf_raymarch = false;
        h.frame_timed();
        h.st.settings.sdf_raymarch = true;
        h.frame_timed();
        for (name, target, dist, yaw, pitch) in views {
            // the old way close up past 800 shapes: seconds a frame, the
            // GPU lost on Romain's PC at 1 600 (the app never takes it for
            // an object of 32 shapes or more)
            if !regions && name == "close" && n > 800 {
                say(&mut log, format!("raymarch {name:6} tiles    skipped (past 800 shapes the old way loses the GPU)"));
                continue;
            }
            h.st.camera.target = target;
            h.st.camera.dist = dist;
            h.st.camera.yaw = yaw;
            h.st.camera.pitch = pitch;
            h.steps(2);
            let tv = h.frame_timed();
            let ms = (0..2).map(|_| h.gpu_frame()).fold(f64::MAX, f64::min);
            let how = if regions { "regions" } else { "tiles" };
            say(&mut log, format!("raymarch {name:6} {how:8} {ms:8.0} ms (view change: draw {:.1} ms)", tv[2]));
            h.shot(&format!("sdf-stress/ray-{name}-{how}"));
            if std::env::var("FORME_SDF_HEAT").is_ok() {
                nurbs_app::render::SDF_HEAT.store(true, std::sync::atomic::Ordering::Relaxed);
                h.shot(&format!("sdf-stress/ray-{name}-{how}-heat"));
                nurbs_app::render::SDF_HEAT.store(false, std::sync::atomic::Ordering::Relaxed);
            }
        }
        h.st.camera.target = all.0;
        h.st.camera.dist = all.1;
        h.st.camera.yaw = all.2;
        h.st.camera.pitch = all.3;
    }
    nurbs_app::render::SDF_NO_REGIONS.store(false, std::sync::atomic::Ordering::Relaxed);
    std::fs::create_dir_all(format!("{}/sdf-stress", h.out)).ok();
    std::fs::write(format!("{}/sdf-stress/sdf-stress-{n}.txt", h.out), log).ok();
}

/// `sdf-pop`: the raymarch's resolution in a pop-up under RAYMARCH (Romain
/// 12 Dec., 10 h 02): hovered, its three chips; the pointer down into it
/// and 1:4 clicked; away from both, it closes.
fn sdf_pop(h: &mut Harness) {
    use egui::{Id, Rect};
    let mut d = Doc::default();
    let fid = d.add_mesh(nurbs_kernel::mesh::MeshKind::Sdf, &[], vec![], DVec3::ZERO, DQuat::IDENTITY, "Grenade");
    if let Some(m) = d.feature_mut(fid).unwrap().mesh.as_mut() {
        let mut model = nurbs_kernel::mesh::SdfModel::new();
        model.scene = forme_core::demo::grenade();
        m.make_mut().sdf = Some(model);
    }
    h.reset(d, "SDF pop");
    h.key(egui::Key::F4);
    h.st.sdf_settle();
    h.st.settings.sdf_raymarch = true;
    h.st.settings.sdf_ray_scale = 2;
    h.st.frame_all();
    h.settle();
    h.st.sdf_settle();
    h.steps(3);
    let get = |h: &Harness, id: Id| h.ctx.data(|d| d.get_temp::<Rect>(id));
    let chip = get(h, Id::new("raymarch-chip")).expect("the RAYMARCH chip drawn");
    assert!(get(h, Id::new("raymarch-pop")).is_none(), "the pop-up open before the pointer came");
    h.move_to(chip.center());
    h.steps(2);
    assert!(get(h, Id::new("raymarch-pop")).is_some(), "no pop-up under RAYMARCH hovered");
    h.shot("sdf-pop-01-hover");
    // down through the gap onto its 1:4
    let four = get(h, Id::new("raymarch-pop").with(4u32)).expect("its 1:4 chip");
    for k in 1..=6 {
        h.move_to(chip.center() + (four.center() - chip.center()) * (k as f32 / 6.0));
    }
    assert!(get(h, Id::new("raymarch-pop")).is_some(), "the pop-up closed on the way down into it");
    h.click(four.center());
    assert_eq!(h.st.settings.sdf_ray_scale, 4, "1:4 not taken");
    assert!(h.st.settings.sdf_raymarch, "the click went to RAYMARCH");
    h.shot("sdf-pop-02-quarter");
    let away = pos2(chip.center().x, chip.center().y + 260.0);
    h.move_to(away);
    h.steps(2);
    assert!(get(h, Id::new("raymarch-pop")).is_none(), "the pop-up stayed open");
    h.shot("sdf-pop-03-away");
    eprintln!("sdf-pop: chip {chip:?}, 1:4 at {four:?}, resolution {}", h.st.settings.sdf_ray_scale);
}

/// Prints what the SDF object worked on holds: its shapes, each one's
/// kind, operation and points.
fn sdf_dump(h: &Harness, what: &str) {
    let Some(f) = h.st.sdf_target().and_then(|id| h.st.doc.feature(id)) else {
        eprintln!("{what}: no SDF object");
        return;
    };
    let s = nurbs_app::sdf::scene_of(f).unwrap();
    let mut out = vec![];
    for n in nurbs_app::sdf::shapes(s) {
        let nd = s.node(n).unwrap();
        let sh = nd.shape().unwrap();
        let pts = sh.profile.as_ref().map(|p| p.points.len()).unwrap_or(sh.points.len());
        out.push(format!("{} {:?} {:?} {} pts", nd.name, sh.kind, nd.combine.mode, pts));
    }
    let tris = f.mesh.as_ref().map(|m| m.faces.len()).unwrap_or(0);
    eprintln!("{what}: {} · {tris} triangles · picked {:?} · readout {:?}", out.join(" | "), h.st.sdf_all(), h.st.gizmo_readout);
}

/// A handle of the gizmo found along the line from `a` to `b` on screen.
fn find_handle(h: &Harness, a: Pos2, b: Pos2, want: impl Fn(nurbs_app::state::Handle) -> bool) -> Option<Pos2> {
    (0..=40).map(|i| a + (b - a) * (i as f32 / 40.0)).find(|p| nurbs_app::viewport::handle_at(&h.st, *p).map(&want).unwrap_or(false))
}

/// A 2D profile drawn and extruded (Romain 12 Dec., 11 h 55: "tracer un
/// contour (polygone à congés, Bézier) puis Extrude ou Revolve"): an L on
/// the ground with a filleted inner corner and a curve point, closed on
/// its first point; a second one drawn on its top as a Carve (a pocket);
/// its points moved in Vertex mode; a third one in the Front view
/// revolved round its left side; raymarched.
fn sdf_profile_scn(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF profile");
    h.key(Key::F4);
    h.steps(3);
    h.st.camera.target = Vec3::new(20.0, 0.0, 16.0);
    h.st.camera.yaw = 0.45;
    h.st.camera.pitch = 1.0;
    h.st.camera.dist = 120.0;
    h.steps(2);
    h.key(Key::L);
    h.steps(2);
    let g = |x: f32, z: f32| Vec3::new(x, 0.0, z);
    let l = [g(0.0, 0.0), g(40.0, 0.0), g(40.0, 14.0), g(16.0, 14.0), g(16.0, 32.0), g(0.0, 32.0)];
    h.move_to(h.screen_of(l[0]));
    h.steps(2);
    h.shot("sdf-profile-01-plane");
    for (i, q) in l.iter().enumerate() {
        let p = h.screen_of(*q);
        h.move_to(p);
        // the point at the top's middle a curve point (Shift + click on it)
        h.click(p);
        if i == 4 {
            h.hold(Modifiers::SHIFT);
            h.click(p);
            h.hold(Modifiers::NONE);
        }
    }
    // the inner corner rounded: Ctrl + drag from it
    let c = h.screen_of(l[3]);
    h.hold(Modifiers::CTRL);
    h.drag(c, h.screen_of(g(16.0 + 7.0, 14.0)), 8, false);
    h.shot("sdf-profile-02-fillet");
    h.press(h.screen_of(g(23.0, 14.0)), false);
    h.hold(Modifiers::NONE);
    h.steps(2);
    let first = h.screen_of(l[0]);
    h.move_to(first);
    h.steps(2);
    h.shot("sdf-profile-03-close");
    eprintln!("drawn: {:?}", h.st.sdf_profile.as_ref().map(|d| d.pts.iter().map(|p| (p.pos, p.smooth, p.radius)).collect::<Vec<_>>()));
    h.click(first);
    h.st.sdf_settle();
    h.steps(3);
    sdf_dump(h, "closed");
    h.shot("sdf-profile-04-extruded");
    // a pocket drawn on its top: Carve, then a rectangle on the face
    h.key(Key::Escape);
    h.st.selection.clear();
    h.st.camera.target = Vec3::new(20.0, 14.0, 16.0);
    h.key(Key::X);
    h.key(Key::L);
    h.steps(2);
    let top = h.st.doc.features.iter().find(|f| nurbs_app::sdf::is_sdf(f)).map(|f| nurbs_app::meshes::world_bounds(f).unwrap().1.y).unwrap_or(6.0);
    let t = |x: f32, z: f32| Vec3::new(x, top, z);
    let pocket = [t(4.0, 4.0), t(12.0, 4.0), t(12.0, 26.0), t(4.0, 26.0)];
    eprintln!("top {top}, mode {:?}, armed {}", h.st.sdf.mode, h.st.sdf_profile.is_some());
    for q in pocket {
        let p = h.screen_of(q);
        h.move_to(p);
        h.click(p);
        eprintln!("  click {q} at {p:?}: {:?}", h.st.sdf_profile.as_ref().map(|d| (d.pts.iter().map(|x| x.pos).collect::<Vec<_>>(), d.plane.map(|pl| (pl.base.origin, pl.base.n, pl.on)))));
    }
    h.move_to(h.screen_of(pocket[0]));
    h.steps(2);
    h.shot("sdf-profile-05-on-the-top");
    h.click(h.screen_of(pocket[0]));
    h.st.sdf_settle();
    h.steps(3);
    sdf_dump(h, "pocket");
    h.shot("sdf-profile-06-pocket");
    // the L's points: Vertex mode, a corner dragged out by its X arrow
    h.st.sdf.mode = forme_core::CombineMode::Add;
    let l_node = h.st.sdf_target().and_then(|id| h.st.doc.feature(id)).and_then(|f| nurbs_app::sdf::scene_of(f)).map(|s| nurbs_app::sdf::shapes(s)[0]);
    if let (Some(id), Some(n)) = (h.st.sdf_target(), l_node) {
        h.st.sdf_sel = Some((id, n));
    }
    h.key_now(Key::Num1);
    h.steps(2);
    let corner = h.screen_of(Vec3::new(40.0, top, 0.0));
    h.click(corner);
    h.steps(2);
    eprintln!("points picked: {:?}", h.st.sdf_verts);
    let hs = h.st.pts_handles();
    eprintln!("handles: {:?}", hs.iter().map(|x| x.0).collect::<Vec<_>>());
    h.shot("sdf-profile-07-points");
    if let Some((_, base, tip)) = hs.iter().find(|x| x.0 == Handle::SdfCorner(0)).copied() {
        let (a, b) = (h.screen_of(base.as_vec3()), h.screen_of(tip.as_vec3()));
        if let Some(at) = find_handle(h, a, b, |x| x == Handle::SdfCorner(0)) {
            let to = at + (b - a).normalized() * 70.0;
            h.drag(at, to, 10, false);
            h.steps(2);
            h.shot("sdf-profile-08-point-moved");
            h.press(to, false);
            h.step();
        } else {
            eprintln!("!! no X arrow under the pointer");
        }
    }
    h.st.sdf_settle();
    h.steps(2);
    sdf_dump(h, "point moved");
    // a vase: drawn in the Front view, revolved round its left side
    h.key_now(Key::Num4);
    h.key(Key::Escape);
    h.st.selection.clear();
    h.st.sdf_sel = None;
    h.st.camera.target = Vec3::new(80.0, 20.0, 0.0);
    h.st.camera.yaw = 0.0;
    h.st.camera.pitch = 0.0;
    h.st.camera.dist = 140.0;
    h.steps(2);
    h.key(Key::L);
    let f = |x: f32, y: f32| Vec3::new(x, y, 0.0);
    let vase = [f(70.0, 0.0), f(84.0, 0.0), f(86.0, 4.0), f(92.0, 18.0), f(82.0, 34.0), f(86.0, 42.0), f(70.0, 42.0)];
    for (i, q) in vase.iter().enumerate() {
        let p = h.screen_of(*q);
        h.move_to(p);
        h.click(p);
        if i == 3 || i == 4 {
            h.hold(Modifiers::SHIFT);
            h.click(p);
            h.hold(Modifiers::NONE);
        }
    }
    h.move_to(h.screen_of(vase[0]));
    h.steps(2);
    h.shot("sdf-profile-09-vase-drawn");
    h.click(h.screen_of(vase[0]));
    h.st.sdf_settle();
    h.steps(2);
    // the window's Revolve (round its left side: the points shifted, the
    // transform the other way, as `sdf_pts_shape_rows` does)
    let lo = h.st.sdf_pts().and_then(|x| x.2.profile.map(|p| p.hull_points().iter().fold(f32::MAX, |m, q| m.min(q.x)))).unwrap_or(0.0);
    h.st.sdf_edit_node("Revolve profile", move |x| {
        if let Some(p) = x.shape_mut().and_then(|s| s.profile.as_mut()) {
            p.mode = forme_core::ProfileMode::Revolve;
            for q in p.points.iter_mut() {
                q.pos.x -= lo;
            }
        }
        x.transform.pos += x.transform.rot * (Vec3::X * lo * x.transform.scale);
    });
    h.st.sdf_settle();
    h.st.camera.yaw = 0.5;
    h.st.camera.pitch = 0.45;
    h.steps(2);
    sdf_dump(h, "revolved");
    h.shot("sdf-profile-10-vase");
    // all of it, then raymarched
    h.st.selection.clear();
    h.st.sdf_sel = None;
    h.st.frame_all();
    h.settle();
    h.st.camera.dist *= 1.1;
    h.steps(2);
    h.shot("sdf-profile-11-all");
    h.st.settings.sdf_raymarch = true;
    h.steps(3);
    h.shot("sdf-profile-12-raymarched");
    h.st.settings.sdf_raymarch = false;
}

/// The Polyhedron (H): a block of 8 free points whose hull is the shape;
/// a corner pulled up, a point pulled inward (refused: it would sink), an
/// edge chamfered, a face pushed out by its arrow; raymarched.
fn sdf_poly_scn(h: &mut Harness) {
    use egui::Key;
    use forme_core::poly;
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF polyhedron");
    h.key(Key::F4);
    h.steps(3);
    h.key(Key::H);
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.45;
    h.st.camera.dist *= 1.6;
    h.steps(2);
    sdf_dump(h, "made");
    h.shot("sdf-poly-01-made");
    let m = h.st.sdf_pts().map(|x| x.3).unwrap();
    let pts = h.st.sdf_pts().map(|x| x.2.points.clone()).unwrap();
    // Vertex mode: the top corner nearest the eye
    h.key_now(Key::Num1);
    h.steps(2);
    let eye = h.st.view().eye;
    let (i, _) = pts.iter().enumerate().filter(|(_, p)| p.y > 0.0).map(|(i, p)| (i, m.transform_point3(*p).distance(eye))).min_by(|a, b| a.1.total_cmp(&b.1)).unwrap();
    let at = h.screen_of(m.transform_point3(pts[i]));
    h.click(at);
    h.steps(2);
    eprintln!("corner {i} picked: {:?}", h.st.sdf_verts);
    h.shot("sdf-poly-02-corner");
    // its Y arrow pulled up
    let hs = h.st.pts_handles();
    if let Some((_, base, tip)) = hs.iter().find(|x| x.0 == Handle::SdfCorner(1)).copied() {
        let (a, b) = (h.screen_of(base.as_vec3()), h.screen_of(tip.as_vec3()));
        if let Some(p) = find_handle(h, a, b, |x| x == Handle::SdfCorner(1)) {
            let to = p + (b - a).normalized() * 60.0;
            h.drag(p, to, 10, false);
            h.steps(2);
            h.shot("sdf-poly-03-corner-up");
            h.press(to, false);
            h.step();
        } else {
            eprintln!("!! no Y arrow under the pointer");
        }
    }
    h.st.sdf_settle();
    sdf_dump(h, "corner up");
    eprintln!("corner {i} at {:?}", h.st.sdf_pts().map(|x| x.2.points[i]));
    // the same corner pulled along −Z over the back top corner (which
    // would sink into the shape): refused, it stops at the last place taken
    let hs = h.st.pts_handles();
    if let Some((_, base, tip)) = hs.iter().find(|x| x.0 == Handle::SdfCorner(2)).copied() {
        let (a, b) = (h.screen_of(base.as_vec3()), h.screen_of(tip.as_vec3()));
        if let Some(p) = find_handle(h, a, b, |x| x == Handle::SdfCorner(2)) {
            // step by step until a move is refused, then let go there
            let dir = (b - a).normalized();
            h.press(p, true);
            let mut to = p;
            for k in 1..=40 {
                to = p - dir * (8.0 * k as f32);
                h.move_to(to);
                if h.st.gizmo_readout.as_deref().is_some_and(|r| r.contains("sink")) {
                    break;
                }
            }
            h.steps(2);
            eprintln!("pulled in: readout {:?}", h.st.gizmo_readout);
            h.shot("sdf-poly-04-sinks-refused");
            h.press(to, false);
            h.step();
        }
    }
    h.st.sdf_settle();
    sdf_dump(h, "after the refusal");
    eprintln!("corner {i} at {:?}", h.st.sdf_pts().map(|x| x.2.points[i]));
    // Edge mode: an edge chamfered (the window's Chamfer edge)
    h.key_now(Key::Num2);
    h.steps(2);
    let (_, _, sh, m) = h.st.sdf_pts().unwrap();
    let hull = poly::hull(&sh.points).unwrap();
    let e = *hull.edges.iter().filter(|e| sh.points[e[0]].y > 0.0 && sh.points[e[1]].y > 0.0).min_by(|a, b| {
        let d = |e: &[usize; 2]| m.transform_point3((sh.points[e[0]] + sh.points[e[1]]) * 0.5).distance(h.st.view().eye);
        d(a).total_cmp(&d(b))
    }).unwrap();
    let mid = h.screen_of(m.transform_point3((sh.points[e[0]] + sh.points[e[1]]) * 0.5));
    h.click(mid);
    h.steps(2);
    eprintln!("edge picked: {:?}", h.st.sdf_edges);
    h.shot("sdf-poly-05-edge");
    let t = sh.points[e[0]].distance(sh.points[e[1]]) * 0.18;
    let ok = h.st.sdf_pts_edit("Chamfer edge", false, |s| match poly::chamfer_edge(&s.points, e, t) {
        Some(p) => {
            s.points = p;
            true
        }
        None => false,
    });
    h.st.sdf_edges.clear();
    h.st.sdf_settle();
    h.steps(2);
    eprintln!("chamfered: {ok}");
    sdf_dump(h, "edge chamfered");
    h.shot("sdf-poly-06-chamfered");
    // Face mode: the face towards +X pushed out by its arrow
    h.key_now(Key::Num3);
    h.steps(2);
    let (_, _, sh, m) = h.st.sdf_pts().unwrap();
    let hull = poly::hull(&sh.points).unwrap();
    let fi = (0..hull.faces.len()).max_by(|a, b| hull.planes[*a][0].total_cmp(&hull.planes[*b][0])).unwrap();
    let fc = hull.face_middle(&sh.points, fi);
    h.click(h.screen_of(m.transform_point3(fc)));
    h.steps(2);
    eprintln!("face picked: {:?}", h.st.sdf_faces);
    let hs = h.st.pts_handles();
    if let Some((_, base, tip)) = hs.iter().find(|x| x.0 == Handle::SdfMove).copied() {
        let (a, b) = (h.screen_of(base.as_vec3()), h.screen_of(tip.as_vec3()));
        if let Some(p) = find_handle(h, a, b, |x| x == Handle::SdfMove) {
            let to = p + (b - a).normalized() * 50.0;
            h.drag(p, to, 10, false);
            h.steps(2);
            h.shot("sdf-poly-07-face-out");
            h.press(to, false);
            h.step();
        } else {
            eprintln!("!! no face arrow under the pointer");
        }
    }
    h.st.sdf_settle();
    sdf_dump(h, "face out");
    h.key_now(Key::Num4);
    h.steps(2);
    h.shot("sdf-poly-08-object");
    h.st.settings.sdf_raymarch = true;
    h.steps(3);
    h.shot("sdf-poly-09-raymarched");
    h.st.settings.sdf_raymarch = false;
}

/// Several shapes picked in one SDF object: entered by a double-click,
/// Shift + click, a Ctrl + Shift rectangle, Ctrl + click; moved by the
/// arrow, turned by the ring, scaled by the white cube, all about their
/// middle; Carve and a material on all; Ctrl + D; Del; Ctrl + Z.
fn sdf_multi_scn(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF multi");
    h.key(Key::F4);
    h.steps(3);
    for k in [Key::B, Key::C, Key::O, Key::T] {
        h.key(k);
        h.st.sdf_settle();
        h.steps(1);
    }
    // laid out apart: a row of four
    let id = h.st.sdf_target().unwrap();
    let ns = nurbs_app::sdf::shapes(nurbs_app::sdf::scene_of(h.st.doc.feature(id).unwrap()).unwrap());
    for (k, n) in ns.iter().enumerate() {
        h.st.sdf_sel = Some((id, *n));
        let x = k as f32 * 26.0 - 39.0;
        h.st.sdf_edit_node("Place", move |nd| nd.transform.pos = Vec3::new(x, 10.0, 0.0));
    }
    h.st.sdf_settle();
    h.key(Key::Escape);
    h.st.sdf_leave();
    h.st.frame_current();
    h.settle();
    h.st.camera.yaw = 0.3;
    h.st.camera.pitch = 0.5;
    h.st.camera.dist *= 1.25;
    h.steps(2);
    let f = h.st.doc.feature(id).unwrap().clone();
    let s = nurbs_app::sdf::scene_of(&f).unwrap().clone();
    let at = |h: &Harness, n| h.screen_of(nurbs_app::sdf::node_world(&f, &s, n).transform_point3(Vec3::ZERO));
    // entered on the cube, the sphere added by Shift + click
    let (p0, p1, p2, p3) = (at(h, ns[0]), at(h, ns[1]), at(h, ns[2]), at(h, ns[3]));
    h.steps(40);
    h.press(p0, true);
    h.press(p0, false);
    h.steps(1);
    h.press(p0, true);
    h.press(p0, false);
    h.steps(3);
    eprintln!("entered: {:?}", h.st.sdf_all());
    h.hold(Modifiers::SHIFT);
    h.steps(30);
    h.click(p2);
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("Shift + click: {:?}", h.st.sdf_all());
    h.shot("sdf-multi-01-two");
    // a rectangle round the cylinder and the torus, Ctrl + Shift: added
    h.hold(Modifiers::CTRL | Modifiers::SHIFT);
    let (a, b) = (pos2(p1.x - 18.0, p1.y - 60.0), pos2(p3.x + 40.0, p3.y + 40.0));
    h.drag(a, b, 12, false);
    h.shot("sdf-multi-02-rectangle");
    h.press(b, false);
    h.step();
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("rectangle: {:?}", h.st.sdf_all());
    h.shot("sdf-multi-03-four");
    // Ctrl + click on the torus's ring (its middle is its hole): taken away
    let ring = h.screen_of(nurbs_app::sdf::node_world(&f, &s, ns[3]).transform_point3(Vec3::X * 8.0));
    h.hold(Modifiers::CTRL);
    h.steps(30);
    h.click(ring);
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("Ctrl + click: {:?}", h.st.sdf_all());
    let w = |h: &Harness, n| nurbs_app::sdf::node_world(h.st.doc.feature(id).unwrap(), nurbs_app::sdf::scene_of(h.st.doc.feature(id).unwrap()).unwrap(), n).transform_point3(Vec3::ZERO);
    let before: Vec<Vec3> = ns.iter().map(|n| w(h, *n)).collect();
    // W: the Y arrow pulled up
    h.key(Key::W);
    h.steps(2);
    let pivot = h.st.pivot().unwrap();
    let (a, b) = (h.screen_of(pivot.as_vec3()), h.screen_of(pivot.as_vec3() + Vec3::Y * 60.0));
    if let Some(p) = find_handle(h, a, b, |x| x == Handle::Axis(1)) {
        h.drag(p, p - egui::vec2(0.0, 80.0), 10, false);
        h.steps(2);
        h.shot("sdf-multi-04-moved");
        h.press(p - egui::vec2(0.0, 80.0), false);
        h.step();
    } else {
        eprintln!("!! no Y arrow");
    }
    h.st.sdf_settle();
    let after: Vec<Vec3> = ns.iter().map(|n| w(h, *n)).collect();
    eprintln!("moved by: {:?}", before.iter().zip(&after).map(|(a, b)| *b - *a).collect::<Vec<_>>());
    // E: a quarter turn round Y about their middle
    h.key(Key::E);
    h.steps(2);
    let pivot = h.st.pivot().unwrap();
    let c = h.screen_of(pivot.as_vec3());
    let ring = (0..72).map(|i| i as f32 * 5.0f32.to_radians()).flat_map(|t| (30..160).step_by(4).map(move |r| c + egui::vec2(t.cos(), t.sin()) * r as f32)).find(|p| nurbs_app::viewport::handle_at(&h.st, *p) == Some(Handle::Rot(1)));
    if let Some(p) = ring {
        let r = p - c;
        let to = c + egui::vec2(-r.y, r.x);
        let mid = c + (r + egui::vec2(-r.y, r.x)) * 0.6;
        h.press(p, true);
        for k in 1..=8 {
            let t = k as f32 / 8.0;
            let q = if t < 0.5 { p + (mid - p) * (t * 2.0) } else { mid + (to - mid) * (t * 2.0 - 1.0) };
            h.move_to(q);
        }
        h.steps(2);
        h.shot("sdf-multi-05-turned");
        eprintln!("turn readout: {:?}", h.st.gizmo_readout);
        h.press(to, false);
        h.step();
    } else {
        eprintln!("!! no Y ring");
    }
    h.st.sdf_settle();
    // R: the white cube dragged right (bigger about their middle)
    h.key(Key::R);
    h.steps(2);
    let c = h.screen_of(h.st.pivot().unwrap().as_vec3());
    if nurbs_app::viewport::handle_at(&h.st, c) == Some(Handle::ScaleAll) {
        h.drag(c, c + egui::vec2(60.0, 0.0), 10, false);
        h.steps(2);
        eprintln!("scale readout: {:?}", h.st.gizmo_readout);
        h.shot("sdf-multi-06-scaled");
        h.press(c + egui::vec2(60.0, 0.0), false);
        h.step();
    } else {
        eprintln!("!! the white cube is not under the pivot: {:?}", nurbs_app::viewport::handle_at(&h.st, c));
    }
    h.st.sdf_settle();
    // Carve on all three, a material on all three
    h.key(Key::X);
    h.st.sdf_settle();
    h.st.apply_material(3);
    h.st.sdf_settle();
    h.key(Key::W);
    h.steps(2);
    sdf_dump(h, "carved");
    h.shot("sdf-multi-07-carved");
    h.key(Key::A);
    h.st.sdf_settle();
    // Ctrl + D: three copies, picked
    h.hold(Modifiers::CTRL);
    h.key_now(Key::D);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    sdf_dump(h, "copied");
    // Del: the copies go, Ctrl + Z: back
    h.key_now(Key::Delete);
    h.st.sdf_settle();
    sdf_dump(h, "deleted");
    h.hold(Modifiers::CTRL);
    h.key_now(Key::Z);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(2);
    sdf_dump(h, "undone");
    h.shot("sdf-multi-08-undone");
    h.st.settings.sdf_raymarch = true;
    h.steps(3);
    h.shot("sdf-multi-09-raymarched");
    h.st.settings.sdf_raymarch = false;
}

fn sdf_cube(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF cube");
    h.key(Key::F4);
    h.steps(3);
    h.key(Key::B);
    h.st.sdf_settle();
    h.steps(2);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(16.0, 10.0, 12.0);
        }
    });
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 2.0;
    h.steps(3);
    let handle = |h: &Harness, k: Handle| h.st.sdf_part_handles().into_iter().find(|x| x.0 == k).map(|x| (x.1.as_vec3(), x.2.as_vec3()));
    let world = |h: &Harness, v: Vec3| {
        let (_, _, _, m) = h.st.sdf_cube().unwrap();
        m.transform_point3(v)
    };
    // Face mode: the top face under the pointer, then picked
    h.key_now(Key::Num3);
    h.steps(2);
    let top = h.screen_of(world(h, Vec3::new(5.0, 10.0, 4.0)));
    h.move_to(top);
    h.steps(2);
    h.shot("sdf-cube-01-face-hover");
    h.click(top);
    h.steps(2);
    eprintln!("face picked: {:?}", h.st.sdf_face());
    h.shot("sdf-cube-02-face-top");
    // its arrow dragged 6 mm up (the Cube's Y)
    let (a, b) = handle(h, Handle::SdfMove).expect("the arrow");
    let grab = a + (b - a) * 0.7;
    let (pg, pt) = (h.screen_of(grab), h.screen_of(grab + Vec3::Y * 6.0));
    h.drag(pg, pt, 10, false);
    h.steps(1);
    h.shot("sdf-cube-03-move-live");
    h.press(pt, false);
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-cube-04-moved");
    // its square dragged half way in: the top scaled to 50 %
    let (mid, sq) = handle(h, Handle::SdfScale).expect("the square");
    let (ps, pt) = (h.screen_of(sq), h.screen_of(mid + (sq - mid) * 0.5));
    h.drag(ps, pt, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-cube-05-scaled");
    // the front face pulled out 5 mm along Z
    let front = h.screen_of(world(h, Vec3::new(6.0, -4.0, 12.0)));
    h.click(front);
    h.steps(2);
    let (a, b) = handle(h, Handle::SdfMove).expect("the front's arrow");
    let grab = a + (b - a) * 0.7;
    let (pg, pt) = (h.screen_of(grab), h.screen_of(grab + Vec3::Z * 5.0));
    h.drag(pg, pt, 10, true);
    h.st.sdf_settle();
    h.steps(2);
    eprintln!("cage: {:?}", h.st.sdf_cube().and_then(|c| c.2.cage));
    h.shot("sdf-cube-06-front");
    // Edge mode: the top / front edge picked, its dot dragged 3 mm in
    h.key_now(Key::Num2);
    h.steps(2);
    let (_, _, sh, m) = h.st.sdf_cube().unwrap();
    let pl = nurbs_app::sdf_cage::planes_of(&sh);
    let [ea, eb] = forme_core::cage::edge_ends(&pl, 0).unwrap();
    let em = m.transform_point3((ea + eb) * 0.5);
    h.move_to(h.screen_of(em));
    h.steps(2);
    h.shot("sdf-cube-07-edge-hover");
    h.click(h.screen_of(em));
    h.steps(2);
    eprintln!("edge picked: {:?} ({})", h.st.sdf_edge(), h.st.sdf_edge().map(forme_core::cage::edge_name).unwrap_or_default());
    let inward = m.transform_vector3(forme_core::cage::edge_inward(&pl, 0)).normalize();
    let (pa, pt) = (h.screen_of(em), h.screen_of(em + inward * 3.0));
    h.drag(pa, pt, 10, false);
    h.steps(1);
    h.shot("sdf-cube-08-bevel-live");
    h.press(pt, false);
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-cube-09-bevel");
    // a vertical edge (front / right), chamfered: Ctrl held while dragged
    let e = forme_core::cage::edge_between(0, 4).unwrap();
    let [ea, eb] = forme_core::cage::edge_ends(&pl, e).unwrap();
    let em = m.transform_point3((ea + eb) * 0.5);
    h.click(h.screen_of(em));
    h.steps(2);
    // seen almost end on from here: the pointer's travel on screen sizes it
    let pa = h.screen_of(em);
    let pt = pa + egui::vec2(-36.0, -10.0);
    h.press(pa, true);
    h.hold(Modifiers::CTRL);
    for i in 1..=10 {
        h.move_to(pa + (pt - pa) * (i as f32 / 10.0));
    }
    h.steps(1);
    h.shot("sdf-cube-10-chamfer-live");
    h.press(pt, false);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(2);
    eprintln!("edges: {:?}", h.st.sdf_cube().map(|c| (0..12).map(|k| c.2.edge_radius(k)).collect::<Vec<_>>()));
    h.shot("sdf-cube-11-chamfer");
    // Ctrl + Z twice: the chamfer, then the bevel gone
    h.hold(Modifiers::CTRL);
    h.key_now(Key::Z);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(2);
    eprintln!("after undo: {:?}", h.st.sdf_cube().map(|c| (0..12).map(|k| c.2.edge_radius(k)).collect::<Vec<_>>()));
    h.hold(Modifiers::CTRL);
    h.key_now(Key::Y);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    // Object mode, the whole shape; then raymarched
    h.key_now(Key::Num4);
    h.steps(2);
    h.st.camera.yaw += 0.5;
    h.steps(2);
    h.shot("sdf-cube-12-object");
    h.st.settings.sdf_raymarch = true;
    h.steps(3);
    h.shot("sdf-cube-13-raymarch");
    h.st.settings.sdf_raymarch = false;
}

fn sdf_tab(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::state::{GizmoMode, Handle};
    h.reset(Doc::default(), "SDF");
    h.key(Key::F4);
    h.steps(3);
    h.shot("sdf-01-tab");
    // B: a new SDF object, a 20 mm cube standing on the ground
    h.key(Key::B);
    h.st.sdf_settle();
    h.steps(2);
    h.st.sdf_edit_node("Fillet", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(16.0, 8.0, 12.0);
            s.round = 1.5;
        }
    });
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 2.2;
    h.steps(3);
    h.shot("sdf-02-cube");
    // O: a sphere on top of it, blended 4 mm
    h.st.sdf.blend = 4.0;
    h.key(Key::O);
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-03-sphere-blend");
    // the gizmo moves the sphere along X: live (coarse), then fine
    let pv = h.st.sdf_pivot().unwrap().as_vec3();
    let a = h.screen_of(pv);
    let b = h.screen_of(pv + Vec3::new(9.0, 0.0, 0.0));
    h.st.set_gizmo(GizmoMode::Move);
    h.st.begin_drag(Handle::Axis(0), [a.x, a.y]);
    for i in 1..=8 {
        let q = a + (b - a) * (i as f32 / 8.0);
        h.st.update_sdf_drag([q.x, q.y]);
        h.steps(1);
    }
    h.shot("sdf-04-move-live");
    eprintln!("sphere at {:?} (from {pv:?})", h.st.sdf_pivot());
    h.st.end_sdf_drag();
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-05-moved");
    // X then C: a cylinder carved from the sphere's top, down through the cube
    h.st.sdf.mode = forme_core::CombineMode::Carve;
    h.st.sdf.blend = 1.0;
    h.key(Key::C);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(4.0, 30.0, 0.0);
        }
    });
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-06-carve");
    // the cube picked by a click on its side, a capsule and a torus added
    let cube = h.screen_of(Vec3::new(-12.0, 8.0, 12.0));
    h.click(cube);
    h.steps(2);
    eprintln!("picked: {:?}", h.st.sdf_sel);
    h.key(Key::A);
    h.st.sdf.blend = 2.0;
    h.key(Key::T);
    h.st.sdf_edit_node("Move", |n| n.transform.pos = Vec3::new(-8.0, 16.0, 0.0));
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-07-torus");
    h.st.set_gizmo(GizmoMode::Rotate);
    h.key(Key::P);
    h.st.sdf_edit_node("Move", |n| {
        n.transform.pos = Vec3::new(0.0, 8.0, 12.0);
        n.transform.rot = glam::Quat::from_rotation_x(std::f32::consts::FRAC_PI_2);
    });
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-08-capsule");
    // the window: the picked shape's settings and the list
    h.st.set_gizmo(GizmoMode::Scale);
    h.steps(2);
    h.shot("sdf-09-cage");
    // the whole object in the Forme tab, beside nothing: a mesh like any
    h.key(Key::F1);
    h.steps(2);
    h.shot("sdf-10-forme-tab");
    // undo all the way back, redo
    let n = h.st.undo_labels().len();
    eprintln!("undo list: {:?}", h.st.undo_labels());
    for _ in 0..3 {
        h.st.undo();
    }
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdf-11-undo3");
    let _ = n;
    // the light theme
    h.key(Key::F4);
    h.st.settings.light = true;
    h.steps(3);
    h.shot("sdf-12-light");
}

/// The SDF tab's shape settings from the engine: Groove / Tongue, Mirror,
/// Repeat in a line and round; the shapes in the outliner.
fn sdf_more(h: &mut Harness) {
    use egui::Key;
    use forme_core::{Axis, CombineMode, Mirror, Repeat};
    h.reset(Doc::default(), "SDF more");
    h.key(Key::F4);
    h.steps(2);
    // a slab
    h.key(Key::B);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(30.0, 4.0, 20.0);
            s.round = 1.0;
        }
        n.transform.pos = Vec3::new(0.0, 4.0, 0.0);
    });
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 1.6;
    h.steps(2);
    // a groove: a cylinder lying across it, its surface cuts a line
    h.st.sdf.blend = 0.0;
    h.key(Key::C);
    h.st.sdf_edit_node("Groove", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(12.0, 40.0, 0.0);
        }
        n.transform.pos = Vec3::new(0.0, 0.0, 0.0);
        n.transform.rot = glam::Quat::from_rotation_x(std::f32::consts::FRAC_PI_2);
        n.combine.mode = CombineMode::Groove;
        n.combine.depth = 1.0;
        n.combine.width = 0.8;
        n.combine.blend = 0.0;
    });
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdfx-01-groove");
    // a boss off the middle, mirrored across X
    h.st.sdf.mode = CombineMode::Add;
    h.st.sdf.blend = 2.0;
    h.key(Key::O);
    h.st.sdf_edit_node("Mirror", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::splat(4.0);
        }
        n.transform.pos = Vec3::new(18.0, 8.0, 8.0);
        n.mirror = Mirror { x: true, y: false, z: false };
    });
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdfx-02-mirror");
    // a row of holes: one carved cylinder repeated 5 times along X
    h.st.sdf.mode = CombineMode::Carve;
    h.st.sdf.blend = 0.5;
    h.key(Key::C);
    h.st.sdf_edit_node("Repeat", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(1.5, 10.0, 0.0);
        }
        n.transform.pos = Vec3::new(-20.0, 4.0, -12.0);
        n.transform.rot = glam::Quat::IDENTITY;
        n.repeat = Repeat::Linear { count: 5, step: Vec3::new(10.0, 0.0, 0.0) };
    });
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdfx-03-repeat-line");
    // a tongue ring round a capsule repeated 8 times round Y
    h.st.sdf.mode = CombineMode::Add;
    h.st.sdf.blend = 1.0;
    h.key(Key::P);
    h.st.sdf_edit_node("Repeat", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(1.2, 3.0, 0.0);
        }
        n.transform.pos = Vec3::new(0.0, 9.0, 9.0);
        n.repeat = Repeat::Radial { count: 8, axis: Axis::Y };
    });
    h.st.sdf_settle();
    h.steps(2);
    h.shot("sdfx-04-repeat-round");
    eprintln!("sdfx: {} triangles", h.st.doc.features.iter().filter_map(|f| f.mesh.as_ref()).map(|m| m.faces.len()).sum::<usize>());
    h.key(Key::F);
    h.settle();
    h.shot("sdfx-05-frame-shape");
}

/// One base for every object (Romain, 21 nov., 0 h 39): the NURBS part,
/// a clay, a Poly cube and an SDF object given materials and a look the
/// same way, listed in one outliner, aligned one onto another.
fn common_meshes(h: &mut Harness) {
    use egui::Key;
    h.reset(test_part(), "Common meshes");
    // a clay, a Poly cube, an SDF object beside the part
    h.key(Key::F2);
    h.st.camera.target = Vec3::new(-60.0, 0.0, 0.0);
    h.key(Key::O);
    h.settle();
    let clay = h.st.selection.first().copied();
    h.key(Key::F3);
    h.st.camera.target = Vec3::new(60.0, 0.0, 0.0);
    h.key(Key::B);
    h.settle();
    let poly = h.st.selection.first().copied();
    h.key(Key::F4);
    h.st.camera.target = Vec3::new(0.0, 0.0, 60.0);
    h.st.sdf_sel = None;
    h.st.selection.clear();
    h.key(Key::B);
    h.st.sdf.blend = 3.0;
    h.key(Key::O);
    h.st.sdf_settle();
    let sdf = h.st.selection.first().copied();
    eprintln!("common: clay {clay:?} poly {poly:?} sdf {sdf:?}");
    h.key(Key::F1);
    h.st.sdf_sel = None;
    // materials: one ball each, the same call as for the part
    for (id, m) in [(clay, 1u32), (poly, 3), (sdf, 4)] {
        if let Some(id) = id {
            h.st.selection = vec![id];
            h.st.apply_material(m);
        }
    }
    h.st.selection.clear();
    h.st.camera.target = Vec3::ZERO;
    h.st.frame_all();
    h.settle();
    h.shot("commonm-01-materials");
    // the clay's ball made see-through and glossy: the clay takes it
    let m = clay.and_then(|id| h.st.doc.feature(id)).map(|f| f.material).unwrap_or(1);
    h.st.edit_look(m, "Transparency", |l| {
        l.transparency = 0.55;
        l.specular = 0.9;
    });
    h.st.end_look();
    h.steps(3);
    h.shot("commonm-02-look-on-clay");
    // Align: the Poly cube onto the SDF object's Max X (3ds Max's Align)
    if let (Some(p), Some(s)) = (poly, sdf) {
        h.st.selection = vec![p];
        h.st.begin_align();
        let c = h.st.doc.feature(s).map(|f| f.origin.as_vec3()).unwrap_or(Vec3::ZERO);
        let at = h.screen_of(c + Vec3::Y * 4.0);
        h.st.align_pick([at.x, at.y]);
        if let Some(a) = h.st.align.as_mut() {
            a.axes = [true, false, true];
            a.cur = nurbs_app::align::AlignPoint::Min;
            a.tgt = nurbs_app::align::AlignPoint::Max;
        }
        h.st.align_update();
        h.steps(3);
        h.shot("commonm-03-align-window");
        h.st.align_ok();
        eprintln!("common: poly now at {:?}, sdf at {:?}", h.st.doc.feature(p).map(|f| f.origin), h.st.doc.feature(s).map(|f| f.origin));
        h.steps(2);
        h.shot("commonm-04-aligned");
    }
    // the outliner with the SDF object's shapes under it
    if let Some(s) = sdf {
        h.st.selection = vec![s];
    }
    h.steps(3);
    h.shot("commonm-05-outliner");
}

/// The base shared by the tabs (Romain, 21 nov.: "tout feature commune…
/// doit marcher sur une base commune"): an SDF object next to the NURBS
/// test part, in the outliner's SDF group, its shapes in the Sub Outliner
/// and the history strip (marker, on / off), a shape's own material, the
/// materials' shader settings, the marking menu in the SDF tab.
fn common_base(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::common::Item;
    h.reset(test_part(), "Common");
    h.key(Key::F4);
    h.steps(2);
    h.key(Key::B);
    h.st.sdf.blend = 3.0;
    h.key(Key::O);
    h.st.sdf.mode = forme_core::CombineMode::Carve;
    h.st.sdf.blend = 1.0;
    h.key(Key::C);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(4.0, 30.0, 0.0);
        }
    });
    let id = h.st.sdf_target().expect("an SDF object");
    h.st.edit("Move", |d| d.feature_mut(id).unwrap().origin.x += 55.0);
    h.st.sdf_settle();
    h.st.frame_all();
    h.settle();
    let items = h.st.element_items(id);
    eprintln!("SDF object {id}: {} shapes {:?}, marker {}", items.len(), items, h.st.item_marker(id));
    assert_eq!(items.len(), 3);
    h.shot("common-01-sdf-items");
    // the sphere picked, Orange on it alone
    if let Item::Shape(_, n) = items[1] {
        h.st.select_item(Item::Shape(id, n));
    }
    h.st.apply_material(2);
    h.st.sdf_settle();
    h.steps(2);
    eprintln!("sphere's material {}, mats {:?}", h.st.item_material(items[1]), h.st.sdf_mats.get(&id).map(|m| m.iter().filter(|x| **x == 3).count()));
    h.shot("common-02-shape-material");
    // the shader settings of Green, edited: the NURBS block wears it too
    h.st.edit("Material", |d| d.features[0].material = 1);
    h.st.edit_look(1, "Material color", |l| {
        l.color = [0.22, 0.48, 0.78];
        l.specular = 0.8;
    });
    h.st.end_look();
    h.steps(3);
    h.shot("common-03-shader-settings");
    // the history marker back to the cube alone, then all back
    h.st.select_item(Item::Feature(id));
    h.st.set_item_marker(id, 1);
    h.st.sdf_settle();
    h.steps(2);
    h.shot("common-04-marker");
    h.st.set_item_marker(id, 3);
    // the carve turned off from the Sub Outliner's switch
    h.st.toggle_item(items[2]);
    h.st.sdf_settle();
    h.steps(2);
    h.shot("common-05-carve-off");
    h.st.toggle_item(items[2]);
    h.st.sdf_settle();
    // the marking menu on the sphere (SDF tab), held open
    let pv = h.st.item_points(items[1]);
    let c = pv.iter().fold(glam::DVec3::ZERO, |a, b| a + *b) / pv.len().max(1) as f64;
    let at = h.screen_of(c.as_vec3());
    h.rpress(at, true);
    h.steps(16);
    eprintln!("marking menu on {:?}", h.st.marking.menu.as_ref().map(|m| m.ctx));
    h.shot("common-06-marking");
    h.rpress(at, false);
    h.steps(2);
    // the NURBS block: its own items, the same lists
    h.key(Key::F1);
    h.st.select_item(Item::Feature(h.st.doc.features[0].id));
    h.steps(3);
    h.shot("common-07-nurbs");
}

fn multi(h: &mut Harness) {
    use egui::Key;
    h.reset(test_part(), "Robot");
    h.shot("multi-1-forme");
    // --- Sculpt: F2, a clay sphere on the block, strokes
    h.key(Key::F2);
    h.steps(2);
    h.st.camera.target = Vec3::new(-10.0, 33.0, 0.0);
    h.key(Key::O);
    h.settle();
    h.st.frame_current();
    h.settle();
    h.shot("multi-2-sculpt-clay");
    let c = Vec3::new(-10.0, 33.0, 0.0);
    let centre = h.screen_of(c);
    let v = h.st.view();
    let k = 1.0 / v.pixel_size_at((c - v.eye).length());
    eprintln!("clay radius on screen: {:.0} points", 10.0 * k);
    h.st.sculpt.radius = (10.0 * k * 0.28).max(12.0);
    h.st.sculpt.strength = 0.8;
    // Draw: a ridge across the front
    h.move_to(centre + vec2(-0.45, 0.1) * 10.0 * k);
    h.steps(2);
    h.shot("multi-3-brush-ring");
    let along = |h: &mut Harness, a: (f32, f32), b: (f32, f32), n: usize| {
        let pa = centre + vec2(a.0, a.1) * 10.0 * k;
        let pb = centre + vec2(b.0, b.1) * 10.0 * k;
        h.drag(pa, pb, n, true);
        h.steps(2);
    };
    for _ in 0..2 {
        along(h, (-0.6, 0.15), (0.6, 0.15), 24);
    }
    // Ctrl: dig eyes
    h.hold(Modifiers::CTRL);
    along(h, (-0.32, -0.25), (-0.22, -0.25), 6);
    h.hold(Modifiers::NONE);
    h.shot("multi-4-sculpt-draw");
    // Grab: pull a horn up from the top
    h.key(Key::G);
    along(h, (0.15, -0.75), (0.35, -1.25), 12);
    // Inflate the cheeks, Pinch the ridge, Smooth (Shift)
    h.key(Key::I);
    along(h, (-0.5, 0.45), (-0.3, 0.5), 10);
    h.key(Key::P);
    along(h, (-0.5, 0.15), (0.5, 0.15), 18);
    h.hold(Modifiers::SHIFT);
    along(h, (-0.2, 0.6), (0.3, 0.6), 10);
    h.hold(Modifiers::NONE);
    h.key(Key::X);
    h.shot("multi-5-sculpt-more");
    eprintln!("undo after the strokes: {:?}", h.st.undo_labels().iter().rev().take(8).collect::<Vec<_>>());
    // --- Poly: F3, a cube beside the part
    h.key(Key::F3);
    h.steps(2);
    h.st.camera.target = Vec3::new(40.0, 10.0, 0.0);
    h.key(Key::B);
    h.steps(2);
    h.st.frame_current();
    h.settle();
    h.shot("multi-6-poly-cube");
    // Face mode, the top face picked, Ctrl + E pulled up, a click
    h.key(Key::Num3);
    let top = h.screen_of(Vec3::new(40.0, 20.0, 0.0));
    h.move_to(top);
    h.steps(2);
    h.click(top);
    h.steps(2);
    h.shot("multi-7-poly-face");
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    let up = top + vec2(0.0, -70.0);
    for i in 1..=10 {
        h.move_to(top + (up - top) * (i as f32 / 10.0));
    }
    h.steps(2);
    h.shot("multi-8-poly-extrude");
    h.click(up);
    h.steps(2);
    // Inset (I): the pointer from outside towards the face's centre (the
    // cube's top where the extrusion left it)
    let top_y = |h: &Harness| h.st.doc.features.iter().find(|f| f.is_mesh() && f.name == "Cube").map(|f| f.bounds().1.y as f32).unwrap_or(20.0);
    let cap = h.screen_of(Vec3::new(40.0, top_y(h), 0.0));
    h.move_to(cap + vec2(90.0, 0.0));
    h.key(Key::I);
    for i in 1..=8 {
        h.move_to(cap + vec2(90.0 - 45.0 * i as f32 / 8.0, 0.0));
    }
    h.click(cap + vec2(45.0, 0.0));
    h.steps(2);
    // and extruded again, up
    let cap = h.screen_of(Vec3::new(40.0, top_y(h), 0.0));
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    for i in 1..=8 {
        h.move_to(cap + vec2(0.0, -45.0 * i as f32 / 8.0));
    }
    h.click(cap + vec2(0.0, -45.0));
    h.steps(2);
    h.shot("multi-9-poly-inset-extrude");
    // Edge loop (Ctrl + R) across the cube's sides
    h.hold(Modifiers::CTRL);
    h.key(Key::R);
    h.hold(Modifiers::NONE);
    let side = h.screen_of(Vec3::new(50.0, 10.0, 0.0));
    let e = h.screen_of(Vec3::new(50.0, 10.0, 10.0));
    let at = side + (e - side) * 0.92;
    h.move_to(at);
    h.steps(2);
    h.shot("multi-10-poly-loop-preview");
    h.click(at);
    h.steps(2);
    // a point moved up (Vertex mode, the move gizmo)
    h.key(Key::W);
    h.key(Key::Num2);
    h.shot("multi-11-poly-loop");
    // smooth preview (Alt + S), Object mode
    h.key(Key::Num4);
    h.hold(Modifiers::ALT);
    h.key(Key::S);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.shot("multi-12-poly-smooth");
    // --- the whole scene, in each tab
    h.st.selection.clear();
    h.st.frame_all();
    h.settle();
    h.key(Key::F1);
    h.steps(3);
    h.shot("multi-13-scene-forme");
    h.key(Key::F2);
    h.st.select_tool();
    h.steps(3);
    h.shot("multi-14-scene-sculpt");
    h.key(Key::F3);
    h.steps(3);
    h.shot("multi-15-scene-poly");
    // the Poly cube selected in Object mode, moved by the gizmo with the
    // part's snapping, as any shape
    let body = h.screen_of(Vec3::new(40.0, 10.0, 10.0));
    h.click(body);
    h.steps(2);
    h.shot("multi-16-poly-selected");
    let names: Vec<String> = h.st.doc.features.iter().map(|f| format!("{} ({})", f.name, f.kind_label())).collect();
    eprintln!("scene: {names:?}");
    eprintln!("model faces {:?}, kernel errors {:?}", h.st.model.as_ref().map(|m| m.faces.len()), h.st.model.as_ref().map(|m| m.errors.clone()));
    // light theme, Sculpt
    h.st.settings.light = true;
    h.key(Key::F2);
    h.steps(3);
    h.shot("multi-17-light-sculpt");
    h.st.settings.light = false;
}

/// The Poly tab's Bevel (Romain 20 nov., 15 h 40: "le bevel comme Maya,
/// avec chamfer et bevel, et surtout en travaillant bien les coins"): a
/// cube's every edge, the pointer widening it, 3 rounded segments, its
/// corner close up; the 4 top edges (mitred corners); a chamfer of 1;
/// a cylinder's top face.
fn poly_bevel(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Bevel");
    h.key(Key::F3);
    h.steps(2);
    h.st.camera.target = Vec3::new(0.0, 10.0, 0.0);
    h.key(Key::B);
    h.steps(2);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.45;
    h.st.frame_current();
    h.settle();
    h.shot("pbevel-0-cube");
    // the whole cube (Object mode): Ctrl + B, the pointer to the right
    let c = h.screen_of(Vec3::new(0.0, 10.0, 0.0));
    let start = c + vec2(160.0, 60.0);
    h.move_to(start);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.shot("pbevel-1-chamfer-live");
    for i in 1..=10 {
        h.move_to(start + vec2(4.0 * i as f32, 0.0));
    }
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    h.key(Key::C);
    h.steps(2);
    h.shot("pbevel-2-round-live");
    h.click(start + vec2(40.0, 0.0));
    h.steps(3);
    let b = h.st.poly_bevel.clone();
    eprintln!("bevel: width {:?} made {:?} segments {:?} faces {:?}", b.as_ref().map(|b| b.width), b.as_ref().map(|b| b.made), b.as_ref().map(|b| b.segments), b.as_ref().map(|b| b.faces.len()));
    h.shot("pbevel-3-kept");
    // its corner, close, seen along the cube's diagonal (no gizmo, nothing
    // tinted: the faces as they are)
    h.key(Key::Q);
    h.st.poly_sel = None;
    h.move_to(pos2(1200.0, 700.0)); // over the help box: no face hovered
    h.st.camera.target = Vec3::new(7.0, 17.0, 7.0);
    h.st.camera.yaw = 0.785;
    h.st.camera.pitch = 0.62;
    h.st.camera.dist *= 0.55;
    h.steps(3);
    h.shot("pbevel-4-corner");
    // 4 segments, then 5 (odd: a small polygon in the middle)
    if let Some(b) = h.st.poly_bevel.clone() {
        for (segs, chamfer, name) in [(4, false, "pbevel-5-corner-4"), (5, false, "pbevel-6-corner-5"), (1, true, "pbevel-7-corner-chamfer"), (3, true, "pbevel-7b-corner-chamfer-3")] {
            h.st.set_poly_bevel(b.width, segs, chamfer, true);
            h.st.end_live();
            h.st.poly_sel = None;
            h.steps(2);
            h.shot(name);
        }
    }
    h.key(Key::W);
    eprintln!("undo: {:?}", h.st.undo_labels().iter().rev().take(6).collect::<Vec<_>>());
    // back to the cube, its 4 top edges (Edge mode)
    while h.st.undo_labels().last().map(|l| l.starts_with("Bevel")).unwrap_or(false) {
        h.st.undo();
        h.steps(1);
    }
    h.st.camera.target = Vec3::new(0.0, 10.0, 0.0);
    h.st.frame_current();
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.45;
    h.settle();
    h.key(Key::Num2);
    let mids = [Vec3::new(0.0, 20.0, 10.0), Vec3::new(10.0, 20.0, 0.0), Vec3::new(0.0, 20.0, -10.0), Vec3::new(-10.0, 20.0, 0.0)];
    for (i, m) in mids.iter().enumerate() {
        let p = h.screen_of(*m);
        if i > 0 {
            h.hold(Modifiers::SHIFT);
        }
        h.move_to(p);
        h.click(p);
    }
    h.hold(Modifiers::NONE);
    eprintln!("picked edges: {:?}", h.st.poly_sel.as_ref().map(|s| s.edges.clone()));
    h.shot("pbevel-8-top-edges");
    h.move_to(start);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    h.key(Key::C);
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    for i in 1..=8 {
        h.move_to(start + vec2(1.5 * i as f32, 0.0));
    }
    h.steps(2);
    h.shot("pbevel-9a-top-live");
    h.click(start + vec2(12.0, 0.0));
    h.steps(2);
    let b = h.st.poly_bevel.clone();
    eprintln!("mitre: width {:?} made {:?} segments {:?}", b.as_ref().map(|b| b.width), b.as_ref().map(|b| b.made), b.as_ref().map(|b| b.segments));
    h.shot("pbevel-9-top-mitre");
    // a cylinder beside: its top face's edges, rounded
    h.st.camera.target = Vec3::new(35.0, 10.0, 0.0);
    h.key(Key::Num4);
    h.key(Key::C);
    h.steps(2);
    h.st.camera.target = Vec3::new(17.0, 10.0, 0.0);
    h.st.camera.dist *= 1.5;
    h.steps(2);
    h.key(Key::Num3);
    let top = h.screen_of(Vec3::new(35.0, 20.0, 0.0));
    h.move_to(top);
    h.steps(2);
    h.click(top);
    h.steps(2);
    eprintln!("cylinder: selection {:?} mode {:?} picked faces {:?}", h.st.selection, h.st.sel_mode, h.st.poly_sel.as_ref().map(|s| (s.id, s.faces.clone())));
    let s0 = h.screen_of(Vec3::new(50.0, 10.0, 0.0));
    h.move_to(s0);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    if h.st.poly_bevel.as_ref().map(|b| b.chamfer).unwrap_or(false) {
        h.key(Key::C);
    }
    for i in 1..=6 {
        h.move_to(s0 + vec2(1.5 * i as f32, 0.0));
    }
    h.click(s0 + vec2(9.0, 0.0));
    h.steps(2);
    h.shot("pbevel-10-cylinder");
    // the smooth preview over the bevelled cube (the bevel holds its edges)
    h.key(Key::Num4);
    h.st.selection.clear();
    h.steps(2);
    h.shot("pbevel-11-both");
}

/// The Poly tab's Cut (Maya's Multi-Cut, K): points on edges joined across
/// the faces, a vertex taken, Ctrl + click an edge loop at a quarter.
fn poly_cut(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Cut");
    h.key(Key::F3);
    h.steps(2);
    h.st.camera.target = Vec3::new(0.0, 10.0, 0.0);
    h.key(Key::B);
    h.steps(2);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.45;
    h.st.frame_current();
    h.settle();
    h.key(Key::K);
    // the front face (z = +10): its top edge at a third, its bottom edge at
    // two thirds; on round the right face to its far top corner
    let a = h.screen_of(Vec3::new(-10.0 + 20.0 / 3.0, 20.0, 10.0));
    h.move_to(a);
    h.steps(2);
    h.shot("pcut-1-hover");
    h.click(a);
    let b = h.screen_of(Vec3::new(10.0 - 20.0 / 3.0 - 1.0, 0.0, 10.0));
    h.move_to(b);
    h.steps(2);
    h.shot("pcut-2-line");
    h.click(b);
    // the front right vertical edge, then the right face's far top corner
    let c = h.screen_of(Vec3::new(10.0, 6.0, 10.0));
    h.click(c);
    let d = h.screen_of(Vec3::new(10.0, 20.0, -10.0));
    h.move_to(d);
    h.steps(2);
    h.shot("pcut-3-to-vertex");
    h.click(d);
    h.key(Key::Enter);
    h.steps(2);
    eprintln!("cut: tool {:?}, picked {:?}, undo {:?}", h.st.tool, h.st.poly_sel.as_ref().map(|s| s.edges.clone()), h.st.undo_labels().iter().rev().take(3).collect::<Vec<_>>());
    h.shot("pcut-4-done");
    // Ctrl + click on the left part of the top's back edge: a loop at a quarter
    h.key(Key::K);
    let e = h.screen_of(Vec3::new(-5.0, 20.0, -10.0));
    h.hold(Modifiers::CTRL);
    h.move_to(e);
    h.steps(2);
    h.shot("pcut-5-loop-preview");
    h.click(e);
    h.hold(Modifiers::NONE);
    h.key(Key::Enter);
    h.steps(2);
    h.shot("pcut-6-loop");
}

/// The Sculpt tab's Clay Buildup (V; Romain 20 nov., 15 h 40): square
/// strokes of clay, layered, beside the Clay brush's.
fn buildup(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Buildup");
    h.key(Key::F2);
    h.steps(2);
    h.st.camera.target = Vec3::new(0.0, 10.0, 0.0);
    h.key(Key::B);
    h.settle();
    h.st.camera.yaw = 0.0;
    h.st.camera.pitch = 0.0;
    h.st.frame_current();
    h.settle();
    let c = Vec3::new(0.0, 10.0, 10.0);
    let centre = h.screen_of(c);
    let v = h.st.view();
    let k = 1.0 / v.pixel_size_at((c - v.eye).length());
    h.st.sculpt.radius = (10.0 * k * 0.22).max(12.0);
    h.st.sculpt.strength = 0.7;
    h.st.sculpt.mirror = false;
    h.key(Key::V);
    h.move_to(centre + vec2(-0.5, -0.45) * 10.0 * k);
    h.steps(2);
    h.shot("buildup-1-square");
    let along = |h: &mut Harness, a: (f32, f32), b: (f32, f32), n: usize| {
        let pa = centre + vec2(a.0, a.1) * 10.0 * k;
        let pb = centre + vec2(b.0, b.1) * 10.0 * k;
        h.drag(pa, pb, n, true);
        h.steps(2);
    };
    // three layers along the top, two across, one diagonal
    for _ in 0..3 {
        along(h, (-0.65, -0.45), (0.65, -0.45), 26);
    }
    for _ in 0..2 {
        along(h, (-0.45, -0.2), (-0.45, 0.6), 18);
    }
    along(h, (0.0, 0.0), (0.55, 0.55), 18);
    // Clay (C) below for comparison
    h.key(Key::C);
    along(h, (-0.1, 0.55), (0.65, 0.55), 18);
    h.key(Key::V);
    h.move_to(centre + vec2(0.3, 0.2) * 10.0 * k);
    h.steps(2);
    h.shot("buildup-2-strokes");
    h.st.camera.yaw = 0.7;
    h.st.camera.pitch = 0.5;
    h.steps(3);
    h.shot("buildup-3-side");
}

/// The Poly tab's smoothing angle (Maya's normal angle; Romain 20 nov.,
/// 17 h 15): a cube bevelled round in 3 rows, a cylinder and a sphere,
/// every edge hard, then at 30° (the rows, the side, the sphere smooth;
/// the cube's faces and the caps hard).
fn poly_angle(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Smooth angle");
    h.key(Key::F3);
    h.steps(2);
    h.st.camera.target = Vec3::new(0.0, 10.0, 0.0);
    h.key(Key::B);
    h.steps(2);
    let cube = h.st.selection.clone();
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.45;
    h.st.frame_current();
    h.settle();
    let start = h.screen_of(Vec3::new(0.0, 10.0, 0.0)) + vec2(160.0, 60.0);
    h.move_to(start);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    h.key(Key::C);
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    h.move_to(start + vec2(3.0, 0.0));
    h.click(start + vec2(3.0, 0.0));
    h.steps(2);
    if let Some(b) = h.st.poly_bevel.clone() {
        h.st.set_poly_bevel(3.0, 3, false, true);
        h.st.end_live();
        eprintln!("bevel {} mm, {} segments, round {}", b.width, b.segments, !b.chamfer);
    }
    h.key(Key::Num4);
    h.st.camera.target = Vec3::new(28.0, 10.0, 0.0);
    h.key(Key::C);
    h.steps(2);
    h.st.camera.target = Vec3::new(56.0, 10.0, 0.0);
    h.key(Key::O);
    h.steps(2);
    h.st.selection.clear();
    h.st.poly_sel = None;
    h.key(Key::Q);
    h.st.camera.target = Vec3::new(33.0, 8.0, 0.0);
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.42;
    h.st.camera.dist = 128.0;
    h.move_to(pos2(1200.0, 700.0));
    h.steps(3);
    let set = |h: &mut Harness, a: f32| {
        h.st.edit("Smooth angle", |d| {
            for f in d.features.iter_mut() {
                if let Some(m) = f.mesh.as_mut() {
                    m.make_mut().angle = a;
                }
            }
        });
        h.st.mesh_gen += 1;
        h.steps(2);
    };
    set(h, 0.0);
    h.shot("pangle-1-hard");
    set(h, 30.0);
    h.shot("pangle-2-angle-30");
    // the cube's window: Smooth angle, Hard / 30° / Soft
    h.st.selection = cube;
    h.steps(14);
    h.shot("pangle-3-window");
}

/// The change of tab animated (Romain 20 nov., 17 h 15): Forme → Sculpt →
/// Poly, a shot every two frames while the colours fade, the pill slides and
/// the tab's tools come in.
fn tab_anim(h: &mut Harness) {
    use egui::Key;
    h.reset(test_part(), "Tabs");
    h.st.settings.tab_anim = true;
    h.move_to(pos2(1200.0, 700.0));
    h.steps(2);
    h.shot("tabanim-00");
    let mut n = 1;
    for k in [Key::F2, Key::F3, Key::F1] {
        h.key(k);
        for _ in 0..11 {
            h.shot(&format!("tabanim-{n:02}"));
            n += 1;
            h.steps(2);
        }
        h.steps(4);
        h.shot(&format!("tabanim-{n:02}"));
        n += 1;
    }
}


/// The linked surface (Romain 20 nov., 18 h 12: "une surface… peut avoir les
/// trois états à la fois"): a path of four points made a NURBS surface, its
/// contour waved (Vertex mode, the gizmo), switched to Poly, four faces
/// extruded, back to NURBS (the extrusion rides on it, shown, not
/// editable), a corner raised, a Carve cylinder through the middle (a hole
/// in both states, the extrusion cut in half), back to Poly, the cylinder
/// moved.
fn linked(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::linked::cvs_world;
    use nurbs_kernel::patch::{is_corner, PatchState, CONTOUR};
    h.reset(Doc::default(), "Linked surface");
    let view = |h: &mut Harness| {
        h.st.camera.yaw = 0.55;
        h.st.camera.pitch = 0.6;
        h.st.camera.target = Vec3::new(16.0, 2.0, 4.0);
        h.st.camera.dist = 175.0;
        h.steps(2);
    };
    view(h);
    // 1. the Path tool: four clicks, the first one again closes it
    h.key(Key::P);
    let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
    let first = g(h, -35.0, 25.0);
    h.click(first);
    h.click(g(h, 35.0, 25.0));
    h.click(g(h, 22.0, -25.0));
    h.click(g(h, -22.0, -25.0));
    h.move_to(first);
    h.steps(2);
    h.click(first);
    h.settle();
    let Some(path) = h.st.doc.features.iter().rev().find(|f| f.is_path()).map(|f| f.id) else {
        eprintln!("linked: no path made");
        return;
    };
    h.st.tool = Tool::Select;
    h.st.selection = vec![path];
    h.move_to(pos2(1200.0, 700.0));
    h.steps(14);
    h.shot("lsurf-01-path");
    // 2. its window's Linked surface button, clicked
    let made = |h: &Harness| h.st.single().and_then(|f| nurbs_app::linked::patch_of(f)).is_some();
    h.move_to(pos2(1206.0, 552.0));
    h.steps(2);
    h.click(pos2(1206.0, 552.0));
    h.steps(3);
    if made(h) {
        eprintln!("linked: made by its window's button");
    } else {
        eprintln!("linked: the button was not hit, made directly");
        if !h.st.make_linked_surface() {
            eprintln!("linked: not made");
            return;
        }
    }
    let id = h.st.selection[0];
    h.steps(14);
    h.shot("lsurf-02-surface");
    // 3. the contour waved: Vertex mode, a point clicked, the gizmo's Y arrow
    h.key(Key::Num1);
    h.key(Key::W);
    h.steps(2);
    let cv = |h: &Harness| cvs_world(h.st.doc.feature(id).unwrap()).unwrap();
    let lift = |h: &mut Harness, k: usize, d: f32| {
        let c = cv(h)[k];
        h.click(h.screen_of(c));
        h.steps(2);
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Y * 10.0) - s0).normalized();
        let a = s0 + dir * 50.0;
        let b = h.screen_of(c + Vec3::Y * d) + dir * 50.0;
        h.move_to(a);
        h.steps(2);
        h.drag(a, b, 12, true);
        h.steps(2);
        let after = cv(h)[k];
        eprintln!("linked: point {k} moved {:.2} mm up", after.y - c.y);
    };
    let c = cv(h);
    let mut tangents: Vec<usize> = CONTOUR.iter().copied().filter(|k| !is_corner(*k)).collect();
    tangents.sort_by(|a, b| c[*b].z.total_cmp(&c[*a].z));
    let (f1, f2, back) = (tangents[0], tangents[1], tangents[tangents.len() - 1]);
    lift(h, f1, 12.0);
    lift(h, f2, -9.0);
    lift(h, back, 8.0);
    h.move_to(pos2(1200.0, 700.0));
    h.steps(4);
    h.shot("lsurf-03-wave");
    h.key(Key::Num4);
    h.st.selection = vec![id];
    h.steps(14);
    h.shot("lsurf-04-wave-object");
    // 4. POLY in its window, clicked: the Poly tab, the layer as a mesh
    h.move_to(pos2(993.0, 455.0));
    h.steps(2);
    h.click(pos2(993.0, 455.0));
    h.steps(3);
    let now = nurbs_app::linked::state_of(h.st.doc.feature(id).unwrap());
    if now == Some(PatchState::Poly) {
        eprintln!("linked: POLY clicked in its window");
    } else {
        eprintln!("linked: POLY not hit ({now:?}), switched directly");
        h.st.set_patch_state(id, PatchState::Poly);
    }
    h.steps(14);
    h.shot("lsurf-05-poly");
    // 5. Face mode: four faces (two by two, from the middle), Ctrl + E
    h.key(Key::Num3);
    h.steps(2);
    let f = h.st.doc.feature(id).unwrap().clone();
    let pts = nurbs_app::meshes::world_points(&f);
    let m = f.mesh.clone().unwrap();
    let bind = m.patch.as_ref().unwrap().bind.clone();
    let count = |k: usize| {
        let mut v: Vec<i32> = bind.iter().map(|b| (b[k] * 1000.0).round() as i32).collect();
        v.sort();
        v.dedup();
        v.len() - 1
    };
    let (nu, nv) = (count(0), count(1));
    let du = 1.0 / nu as f32;
    let dv = 1.0 / nv as f32;
    // the grid's faces two by two from the middle (j * nu + i)
    let mut picks = vec![];
    for j in [nv / 2, nv / 2 + 1] {
        for i in [nu / 2, nu / 2 + 1] {
            let q = &m.faces[j * nu + i];
            picks.push((j * nu + i, q.iter().map(|x| pts[*x as usize]).sum::<Vec3>() / q.len() as f32));
        }
    }
    let _ = (du, dv);
    eprintln!("linked: grid {nu} x {nv}, {} faces picked", picks.len());
    for (n, (_, c)) in picks.iter().enumerate() {
        if n > 0 {
            h.hold(Modifiers::SHIFT);
        }
        h.click(h.screen_of(*c));
        h.hold(Modifiers::NONE);
    }
    let mid = picks.iter().map(|p| p.1).sum::<Vec3>() / picks.len().max(1) as f32;
    let at = h.screen_of(mid);
    h.move_to(at);
    h.steps(2);
    h.shot("lsurf-06-faces");
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    let up = h.screen_of(mid + Vec3::Y * 7.0);
    for k in 1..=8 {
        h.move_to(at + (up - at) * (k as f32 / 8.0));
    }
    h.steps(2);
    h.click(up);
    h.settle();
    h.move_to(pos2(1200.0, 700.0));
    h.steps(4);
    h.shot("lsurf-07-extruded");
    // 6. NURBS again: the extrusion rides on the surface, shown, not editable
    h.st.set_patch_state(id, PatchState::Nurbs);
    h.key(Key::Num4);
    h.st.selection = vec![id];
    h.steps(14);
    h.shot("lsurf-08-nurbs");
    // 7. the contour moved: a corner up (its tangent points with it), a
    //    side's point down; the Poly layer follows
    h.key(Key::Num1);
    h.st.selection = vec![id];
    h.steps(2);
    let c = cv(h);
    // the corner nearest the extrusion
    let corner = [0usize, 3, 12, 15].into_iter().min_by(|a, b| c[*a].distance(mid).total_cmp(&c[*b].distance(mid))).unwrap();
    lift(h, corner, 16.0);
    h.move_to(pos2(1200.0, 700.0));
    h.steps(4);
    h.shot("lsurf-09-contour");
    h.key(Key::Num4);
    h.st.selection = vec![id];
    h.steps(14);
    h.shot("lsurf-10-follows");
    // 8. a Cylinder in Carve through the middle and the extrusion (the
    //    tool on the ground, then its base put under the surface and its
    //    height through it, as the Shape window does)
    let f = h.st.doc.feature(id).unwrap().clone();
    let p = f.mesh.as_ref().unwrap().patch.clone().unwrap();
    let cvm = p.cvs(nurbs_app::meshes::size(&f));
    let x = nurbs_app::linked::to_world(&f);
    // the patch's middle along u (the extrusion's -u side), the
    // extrusion's middle along v: it takes the extrusion's -u half
    let (bu, bv) = ((nu / 2) as f32 * du, (nv / 2 + 1) as f32 * dv);
    let centre = x.transform_point3(nurbs_kernel::patch::eval(&cvm, bu, bv).0);
    let r = 1.25 * (x.transform_point3(nurbs_kernel::patch::eval(&cvm, 0.5 + du, 0.5).0) - x.transform_point3(nurbs_kernel::patch::eval(&cvm, 0.5, 0.5).0)).length();
    h.st.selection.clear();
    h.st.mode = Op::Carve;
    h.st.tool = Tool::Create(PrimKind::Cylinder);
    // pressed on the surface (its plane there, square to Y), dragged out to
    // its radius, then its height: a Carve made there goes through it
    let a = h.screen_of(centre);
    let b = h.screen_of(centre + Vec3::new(r, 0.0, 0.0));
    h.move_to(a);
    h.steps(2);
    h.drag(a, b, 8, true);
    let top = h.screen_of(centre + Vec3::new(0.0, 20.0, 0.0));
    h.move_to(top);
    h.settle();
    h.click(top);
    h.settle();
    h.st.tool = Tool::Select;
    h.st.mode = Op::Add;
    let Some(cyl) = h.st.doc.features.iter().rev().find(|f| matches!(f.prim, Prim::Cylinder { .. })).map(|f| f.id) else {
        eprintln!("linked: no cylinder");
        return;
    };
    let cf = h.st.doc.feature(cyl).unwrap();
    eprintln!("linked: cylinder {:?} {:?} at {:?}", cf.op, cf.prim, cf.origin);
    h.st.selection = vec![cyl];
    h.key(Key::Num4);
    h.st.selection = vec![cyl];
    h.steps(14);
    h.shot("lsurf-11-carve");
    h.st.selection = vec![id];
    h.steps(14);
    h.shot("lsurf-12-carve-nurbs");
    // 9. POLY again: the hole and the extrusion cut in half, a mesh
    h.st.set_patch_state(id, PatchState::Poly);
    h.steps(14);
    h.shot("lsurf-13-carve-poly");
    h.key(Key::Num3);
    h.steps(2);
    h.move_to(h.screen_of(mid + Vec3::new(0.0, 0.0, 0.0)));
    h.steps(4);
    h.shot("lsurf-14-carve-poly-faces");
    // 10. the cylinder moved along X: the hole moves, in both states
    h.key(Key::Num4);
    h.st.edit("Move", |d| {
        if let Some(c) = d.feature_mut(cyl) {
            c.origin.x -= 14.0;
        }
    });
    h.st.selection = vec![id];
    h.move_to(pos2(1200.0, 700.0));
    h.steps(14);
    h.shot("lsurf-15-carve-moved-poly");
    h.st.set_patch_state(id, PatchState::Nurbs);
    h.key(Key::Num4);
    h.st.selection = vec![id];
    h.steps(14);
    h.shot("lsurf-16-carve-moved-nurbs");
    // 11. close, nothing selected: the hole and the halved extrusion in
    // both states, the cylinder back under the extrusion
    h.st.edit("Move", |d| {
        if let Some(c) = d.feature_mut(cyl) {
            c.origin.x += 14.0;
        }
    });
    h.st.selection.clear();
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.75;
    h.st.camera.target = mid + Vec3::new(4.0, 0.0, 0.0);
    h.st.camera.dist = 95.0;
    h.move_to(pos2(1500.0, 120.0));
    h.steps(14);
    h.shot("lsurf-17-close-nurbs");
    h.st.set_patch_state(id, PatchState::Poly);
    h.st.selection.clear();
    h.steps(14);
    h.shot("lsurf-18-close-poly");
    if std::env::var("FORME_LSURF_CORNER").is_ok() {
        h.st.camera.target = centre + Vec3::new(2.0, 0.0, r);
        h.st.camera.dist = 30.0;
        h.steps(6);
        h.shot("lsurf-19-corner-poly");
        h.st.camera.yaw = 0.35 + 0.9;
        h.steps(6);
        h.shot("lsurf-19-corner-poly-side");
        h.st.camera.yaw = 0.35;
        h.st.set_patch_state(id, PatchState::Nurbs);
        h.st.selection.clear();
        h.steps(10);
        h.shot("lsurf-19-corner-nurbs");
    }
    h.st.set_patch_state(id, PatchState::Nurbs);
    h.st.selection.clear();
    h.steps(4);
    let f = h.st.doc.feature(id).unwrap();
    let m = f.mesh.as_ref().unwrap();
    eprintln!("linked: layer {} points, {} faces, {} off the surface; state {:?}", m.verts.len(), m.faces.len(), m.patch.as_ref().unwrap().off_surface().iter().filter(|o| **o).count(), m.patch.as_ref().unwrap().state);
    // 12. scaled 1.5 times in Object mode, then a contour point moved: the
    // extrusion keeps its new height (bound again where it is)
    let tall = |h: &Harness| h.st.doc.feature(id).unwrap().mesh.as_ref().unwrap().patch.as_ref().unwrap().bind.iter().map(|b| b[4]).fold(0.0f32, f32::max);
    let before = tall(h);
    h.st.edit("Scale", |d| {
        if let Some(g) = d.feature_mut(id) {
            if let Prim::Box { x, y, z } = &mut g.prim {
                *x *= 1.5;
                *y *= 1.5;
                *z *= 1.5;
            }
        }
    });
    h.st.move_patch_points(id, &[0], Vec3::new(0.0, 2.0, 0.0));
    eprintln!("linked: extrusion {:.2} mm, scaled 1.5 then a point moved: {:.2} mm", before, tall(h));
    h.st.undo();
    h.st.undo();
}

/// Linked objects (Romain, 20 nov., 23 h: "pousser le Link surface à
/// cylindre et cube… faire aussi le lien avec le Sculpt mode"): a Cube and a
/// Cylinder made linked objects; the cube's top corner raised in NURBS, the
/// cylinder made a barrel; the cube's top extruded in Poly; strokes on it in
/// Sculpt; back in NURBS the clay shown and riding on a corner moved again;
/// the cylinder sculpted and its top ring widened.
fn linked_objects(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::linked::{cvs_world, patch_of};
    use nurbs_kernel::patch::PatchState;
    let mut doc = Doc::default();
    let cube = doc.add(Op::Add, Prim::Box { x: 40.0, y: 20.0, z: 30.0 }, glam::DVec3::new(-35.0, 0.0, 0.0), glam::DQuat::IDENTITY);
    let cyl = doc.add(Op::Add, Prim::Cylinder { radius: 12.0, height: 30.0 }, glam::DVec3::new(30.0, 0.0, 0.0), glam::DQuat::IDENTITY);
    h.reset(doc, "Linked objects");
    let wide = |h: &mut Harness| {
        h.st.camera.yaw = 0.55;
        h.st.camera.pitch = 0.5;
        h.st.camera.target = Vec3::new(-2.0, 14.0, 0.0);
        h.st.camera.dist = 190.0;
        h.steps(2);
    };
    wide(h);
    h.settle();
    h.shot("lobj-01-shapes");
    h.st.selection = vec![cube];
    h.move_to(pos2(1500.0, 120.0));
    h.steps(14);
    h.shot("lobj-02-cube-window");
    let lc = if h.st.make_linked_solid() { h.st.selection[0] } else {
        eprintln!("lobj: cube not made");
        return;
    };
    h.st.selection = vec![cyl];
    h.steps(2);
    let ly = if h.st.make_linked_solid() { h.st.selection[0] } else {
        eprintln!("lobj: cylinder not made");
        return;
    };
    for id in [lc, ly] {
        let f = h.st.doc.feature(id).unwrap();
        let p = patch_of(f).unwrap();
        let m = f.mesh.as_ref().unwrap();
        eprintln!("lobj: {}: {} patches, {} contour points, layer {} points {} faces", f.name, p.count(), p.contour().len(), m.verts.len(), m.faces.len());
    }
    h.st.selection.clear();
    h.settle();
    h.shot("lobj-03-linked");
    // the cube's contour (Vertex mode)
    h.st.selection = vec![lc];
    h.key(Key::Num1);
    h.st.selection = vec![lc];
    h.steps(4);
    h.shot("lobj-04-cube-contour");
    let near = |h: &Harness, id: nurbs_kernel::FeatureId, w: Vec3| -> usize {
        let c = cvs_world(h.st.doc.feature(id).unwrap()).unwrap();
        let p = patch_of(h.st.doc.feature(id).unwrap()).unwrap();
        p.contour().into_iter().min_by(|a, b| c[*a].distance(w).total_cmp(&c[*b].distance(w))).unwrap()
    };
    let k = near(h, lc, Vec3::new(-15.0, 20.0, 15.0));
    h.st.patch_sel = Some(nurbs_app::linked::PatchSel { id: lc, cvs: vec![k] });
    h.st.move_patch_points(lc, &[k], Vec3::new(0.0, 12.0, 0.0));
    h.steps(4);
    h.shot("lobj-05-cube-corner");
    // the cylinder a barrel: the side's seam tangents out, the top ring in
    h.key(Key::Num4);
    h.st.selection = vec![ly];
    h.steps(2);
    {
        let c = cvs_world(h.st.doc.feature(ly).unwrap()).unwrap();
        let p = patch_of(h.st.doc.feature(ly).unwrap()).unwrap().clone();
        let axis = Vec3::new(30.0, 0.0, 0.0);
        let mid: Vec<usize> = p.contour().into_iter().filter(|k| c[*k].y > 2.0 && c[*k].y < 28.0).collect();
        eprintln!("lobj: {} tangent points up the side", mid.len());
        for k in mid {
            let out = Vec3::new(c[k].x - axis.x, 0.0, c[k].z - axis.z).normalize() * 6.0;
            h.st.move_patch_points(ly, &[k], out);
        }
        let corners: Vec<usize> = p.contour().into_iter().filter(|k| p.corner(*k) && c[*k].y > 29.0).collect();
        for k in corners {
            let inn = -Vec3::new(c[k].x - axis.x, 0.0, c[k].z - axis.z).normalize() * 4.0;
            h.st.move_patch_points(ly, &[k], inn);
        }
    }
    h.st.selection = vec![ly];
    h.key(Key::Num1);
    h.st.selection = vec![ly];
    h.steps(4);
    h.shot("lobj-06-cyl-barrel");
    h.key(Key::Num4);
    h.st.selection.clear();
    h.steps(4);
    h.shot("lobj-07-both");
    // the cube to Poly: its top's middle face extruded 8 mm
    h.st.selection = vec![lc];
    h.st.set_patch_state(lc, PatchState::Poly);
    h.key(Key::Num3);
    h.st.selection = vec![lc];
    h.steps(2);
    let f = h.st.doc.feature(lc).unwrap().clone();
    let pts = nurbs_app::meshes::world_points(&f);
    let m = f.mesh.clone().unwrap();
    let top_mid = Vec3::new(-35.0, 20.0, 0.0);
    let (fi, fc) = m
        .faces
        .iter()
        .enumerate()
        .map(|(i, q)| (i, q.iter().map(|x| pts[*x as usize]).sum::<Vec3>() / q.len() as f32))
        .filter(|(_, c)| c.y > 19.0)
        .min_by(|a, b| a.1.distance(top_mid).total_cmp(&b.1.distance(top_mid)))
        .unwrap();
    eprintln!("lobj: top face {fi} at {fc}");
    h.click(h.screen_of(fc));
    h.steps(2);
    let at = h.screen_of(fc);
    h.move_to(at);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    let up = h.screen_of(fc + Vec3::Y * 8.0);
    for k in 1..=8 {
        h.move_to(at + (up - at) * (k as f32 / 8.0));
    }
    h.steps(2);
    h.click(up);
    h.settle();
    h.move_to(pos2(1500.0, 120.0));
    h.steps(4);
    eprintln!("lobj: cube layer now {} faces", h.st.doc.feature(lc).unwrap().mesh.as_ref().unwrap().faces.len());
    h.shot("lobj-08-cube-poly");
    // Sculpt: the Poly layer as clay; Draw strokes across its front
    h.st.set_patch_state(lc, PatchState::Sculpt);
    h.steps(2);
    let f = h.st.doc.feature(lc).unwrap().clone();
    eprintln!("lobj: clay {} points, {} faces, tool {:?}", f.mesh.as_ref().unwrap().verts.len(), f.mesh.as_ref().unwrap().faces.len(), h.st.tool);
    h.st.camera.target = Vec3::new(-35.0, 14.0, 10.0);
    h.st.camera.dist = 110.0;
    h.steps(2);
    let front = Vec3::new(-35.0, 10.0, 15.0);
    let v = h.st.view();
    let kpx = 1.0 / v.pixel_size_at((front - v.eye).length());
    h.st.sculpt.radius = 5.0 * kpx;
    h.st.sculpt.strength = 0.9;
    h.st.sculpt.mirror = false;
    for (a, b) in [(Vec3::new(-50.0, 12.0, 15.0), Vec3::new(-20.0, 12.0, 15.0)), (Vec3::new(-48.0, 6.0, 15.0), Vec3::new(-22.0, 6.0, 15.0))] {
        for _ in 0..3 {
            let (pa, pb) = (h.screen_of(a), h.screen_of(b));
            h.drag(pa, pb, 24, true);
            h.steps(2);
        }
    }
    // a dent with Ctrl
    h.hold(Modifiers::CTRL);
    let (pa, pb) = (h.screen_of(Vec3::new(-40.0, 15.0, 15.0)), h.screen_of(Vec3::new(-30.0, 15.0, 15.0)));
    h.drag(pa, pb, 10, true);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.move_to(pos2(1500.0, 120.0));
    h.steps(4);
    eprintln!("lobj: undo after the strokes: {:?}", h.st.undo_labels().iter().rev().take(4).collect::<Vec<_>>());
    h.shot("lobj-09-cube-sculpt");
    // NURBS: the clay over the surface; another top corner raised, the
    // clay rides on it
    h.st.set_patch_state(lc, PatchState::Nurbs);
    h.key(Key::Num4);
    h.st.selection = vec![lc];
    h.steps(4);
    h.shot("lobj-10-cube-nurbs-clay");
    let shown = |h: &Harness, id: nurbs_kernel::FeatureId| nurbs_app::linked::sculpt_shown(h.st.doc.feature(id).unwrap()).is_some();
    eprintln!("lobj: clay shown in NURBS: {}", shown(h, lc));
    let k = near(h, lc, Vec3::new(-55.0, 20.0, 15.0));
    h.st.move_patch_points(lc, &[k], Vec3::new(-6.0, 10.0, 6.0));
    h.key(Key::Num1);
    h.st.selection = vec![lc];
    h.st.patch_sel = Some(nurbs_app::linked::PatchSel { id: lc, cvs: vec![k] });
    h.steps(4);
    h.shot("lobj-11-clay-follows");
    h.key(Key::Num4);
    h.st.selection.clear();
    h.steps(4);
    h.shot("lobj-12-clay-follows-object");
    // back in Poly: the layer, the clay kept; Sculpt again: it comes back
    h.st.set_patch_state(lc, PatchState::Poly);
    h.st.selection.clear();
    h.steps(4);
    h.shot("lobj-13-cube-poly-again");
    h.st.set_patch_state(lc, PatchState::Sculpt);
    h.st.selection.clear();
    h.steps(4);
    h.shot("lobj-14-cube-sculpt-again");
    h.st.set_patch_state(lc, PatchState::Nurbs);
    // the cylinder: a ring of clay round its side, then its top ring wider
    wide(h);
    h.st.camera.target = Vec3::new(30.0, 15.0, 0.0);
    h.st.camera.dist = 120.0;
    h.st.selection = vec![ly];
    h.st.set_patch_state(ly, PatchState::Sculpt);
    h.steps(2);
    // a ring of strokes round the side facing the eye (points inside the
    // clay: their place on screen is on its front)
    let c0 = Vec3::new(30.0, 15.0, 0.0);
    let eye = h.st.view().eye;
    let face = Vec3::new(eye.x - c0.x, 0.0, eye.z - c0.z).normalize();
    let side = Vec3::Y.cross(face);
    let v = h.st.view();
    h.st.sculpt.radius = 4.0 / v.pixel_size_at((c0 - v.eye).length());
    for (a, b) in [(-0.9f32, 0.9f32)] {
        let r = 9.0;
        for _ in 0..3 {
            let pts: Vec<Pos2> = (0..=16).map(|i| {
                let t = a + (b - a) * i as f32 / 16.0;
                h.screen_of(c0 + (face * t.cos() + side * t.sin()) * r)
            }).collect();
            h.press(pts[0], true);
            for p in &pts[1..] {
                h.move_to(*p);
            }
            h.press(pts[pts.len() - 1], false);
            h.steps(2);
        }
    }
    h.move_to(pos2(1500.0, 120.0));
    h.steps(4);
    h.shot("lobj-15-cyl-sculpt");
    h.st.set_patch_state(ly, PatchState::Nurbs);
    {
        let c = cvs_world(h.st.doc.feature(ly).unwrap()).unwrap();
        let p = patch_of(h.st.doc.feature(ly).unwrap()).unwrap().clone();
        let axis = Vec3::new(30.0, 0.0, 0.0);
        let corners: Vec<usize> = p.contour().into_iter().filter(|k| p.corner(*k) && c[*k].y > 29.0).collect();
        for k in corners {
            let out = Vec3::new(c[k].x - axis.x, 0.0, c[k].z - axis.z).normalize() * 9.0 + Vec3::Y * 4.0;
            h.st.move_patch_points(ly, &[k], out);
        }
    }
    h.st.selection = vec![ly];
    h.key(Key::Num4);
    h.st.selection = vec![ly];
    h.steps(4);
    eprintln!("lobj: cylinder clay shown in NURBS: {}", shown(h, ly));
    h.shot("lobj-16-cyl-clay-follows");
    wide(h);
    h.st.selection.clear();
    h.steps(4);
    h.shot("lobj-17-all");
    // undo all the way back and forth: the states come back as they were
    let n = h.st.undo_labels().len();
    for _ in 0..n {
        h.st.undo();
    }
    h.steps(2);
    for _ in 0..n {
        h.st.redo();
    }
    h.steps(4);
    eprintln!("lobj: undone and redone {n} steps; clay shown {} {}", shown(h, lc), shown(h, ly));
    h.shot("lobj-18-redone");
}

/// The linked surface on a busier part (Romain, 20 nov., 20 h 58: "Test
/// plus complexe comme modèle"): a twisted surface, in Poly a rib bevelled
/// round, a stepped boss, a pocket, an island, an edge loop over them; back
/// in NURBS its contour pulled far; a slot and two holes carved on it.
fn linked_complex(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::linked::cvs_world;
    use nurbs_app::poly::PolySel;
    use nurbs_kernel::patch::{is_corner, PatchState, CONTOUR};
    h.reset(Doc::default(), "Linked surface, complex");
    let view = |h: &mut Harness| {
        h.st.camera.yaw = 0.55;
        h.st.camera.pitch = 0.62;
        h.st.camera.target = Vec3::new(0.0, 4.0, 0.0);
        h.st.camera.dist = 255.0;
        h.steps(2);
    };
    let top = |h: &mut Harness| {
        h.st.camera.yaw = 0.0;
        h.st.camera.pitch = 1.35;
        h.st.camera.target = Vec3::new(0.0, 0.0, 15.0);
        h.st.camera.dist = 300.0;
        h.steps(2);
    };
    let park = |h: &mut Harness, n: usize| {
        h.move_to(pos2(1200.0, 700.0));
        h.steps(n);
    };
    top(h);
    // 1. a trapezoid Path, 120 x 84 (drawn from above: it all fits there)
    h.key(Key::P);
    let g = |h: &Harness, x: f32, z: f32| h.screen_of(Vec3::new(x, 0.0, z));
    let first = g(h, -60.0, 42.0);
    h.click(first);
    h.click(g(h, 60.0, 42.0));
    h.click(g(h, 46.0, -42.0));
    h.click(g(h, -46.0, -42.0));
    h.move_to(first);
    h.steps(2);
    h.click(first);
    h.settle();
    let Some(path) = h.st.doc.features.iter().rev().find(|f| f.is_path()).map(|f| f.id) else {
        eprintln!("lsurfx: no path made");
        return;
    };
    h.st.tool = Tool::Select;
    h.st.selection = vec![path];
    if !h.st.make_linked_surface() {
        let f = h.st.doc.feature(path).unwrap();
        eprintln!("lsurfx: not made: {:?} {:?}", f.prim, f.profile);
        return;
    }
    let id = h.st.selection[0];
    view(h);
    // 2. twisted: the front side's tangents up and down, the back's the
    //    other way, a side's up (Vertex mode, the gizmo's Y arrow)
    h.key(Key::Num1);
    h.key(Key::W);
    h.steps(2);
    let cv = |h: &Harness| cvs_world(h.st.doc.feature(id).unwrap()).unwrap();
    let lift = |h: &mut Harness, k: usize, d: f32| {
        let c = cv(h)[k];
        h.click(h.screen_of(c));
        h.steps(2);
        let s0 = h.screen_of(c);
        let dir = (h.screen_of(c + Vec3::Y * 10.0) - s0).normalized();
        let a = s0 + dir * 50.0;
        let b = h.screen_of(c + Vec3::Y * d) + dir * 50.0;
        h.move_to(a);
        h.steps(2);
        h.drag(a, b, 12, true);
        h.steps(2);
        let after = cv(h)[k];
        eprintln!("lsurfx: point {k} moved {:.2} mm up", after.y - c.y);
    };
    let c = cv(h);
    let mut tangents: Vec<usize> = CONTOUR.iter().copied().filter(|k| !is_corner(*k)).collect();
    tangents.sort_by(|a, b| c[*b].z.total_cmp(&c[*a].z));
    let front = {
        let mut f = vec![tangents[0], tangents[1]];
        f.sort_by(|a, b| c[*a].x.total_cmp(&c[*b].x));
        f
    };
    let back = {
        let n = tangents.len();
        let mut f = vec![tangents[n - 1], tangents[n - 2]];
        f.sort_by(|a, b| c[*a].x.total_cmp(&c[*b].x));
        f
    };
    let side = tangents[2..tangents.len() - 2].iter().copied().min_by(|a, b| c[*a].x.total_cmp(&c[*b].x)).unwrap();
    lift(h, front[0], 16.0);
    lift(h, front[1], -10.0);
    lift(h, back[0], -8.0);
    lift(h, back[1], 14.0);
    lift(h, side, 10.0);
    h.key(Key::Num4);
    h.st.selection = vec![id];
    park(h, 14);
    h.shot("lsurfx-01-twisted");
    // 3. Poly: the layer's grid read once (its faces' places on screen
    //    from above stay while they are not touched)
    h.st.set_patch_state(id, PatchState::Poly);
    h.steps(4);
    let f = h.st.doc.feature(id).unwrap().clone();
    let pts = nurbs_app::meshes::world_points(&f);
    let m = f.mesh.clone().unwrap();
    let bind = m.patch.as_ref().unwrap().bind.clone();
    let count = |k: usize| {
        let mut v: Vec<i32> = bind.iter().map(|b| (b[k] * 1000.0).round() as i32).collect();
        v.sort();
        v.dedup();
        v.len() - 1
    };
    let (nu, nv) = (count(0), count(1));
    eprintln!("lsurfx: grid {nu} x {nv}");
    let face_c = |i: usize, j: usize| {
        let q = &m.faces[j * nu + i];
        q.iter().map(|x| pts[*x as usize]).sum::<Vec3>() / q.len() as f32
    };
    // Face mode, faces clicked from above (Shift adds)
    let pick = |h: &mut Harness, cells: &[(usize, usize)]| {
        top(h);
        h.key(Key::Num3);
        h.steps(2);
        for (n, (i, j)) in cells.iter().enumerate() {
            if n > 0 {
                h.hold(Modifiers::SHIFT);
            }
            h.click(h.screen_of(face_c(*i, *j)));
            h.hold(Modifiers::NONE);
        }
        let got = h.st.poly_sel.as_ref().map(|s| s.faces.len()).unwrap_or(0);
        eprintln!("lsurfx: {} of {} faces picked", got, cells.len());
        view(h);
    };
    let centre_of = |cells: &[(usize, usize)]| cells.iter().map(|(i, j)| face_c(*i, *j)).sum::<Vec3>() / cells.len() as f32;
    // Ctrl + E, the pointer along the normal by `d`, a click
    let extrude = |h: &mut Harness, at3: Vec3, d: f32| {
        let at = h.screen_of(at3);
        h.move_to(at);
        h.steps(2);
        h.hold(Modifiers::CTRL);
        h.key(Key::E);
        h.hold(Modifiers::NONE);
        let to = h.screen_of(at3 + Vec3::Y * d);
        for k in 1..=8 {
            h.move_to(at + (to - at) * (k as f32 / 8.0));
        }
        h.steps(2);
        let label = h.st.gizmo_readout.clone();
        h.click(to);
        h.settle();
        eprintln!("lsurfx: {label:?}");
    };
    // I, the pointer from 60 to 36 points off the faces' centre, a click
    let inset = |h: &mut Harness, at3: Vec3| {
        let c = h.screen_of(at3);
        h.move_to(c + vec2(60.0, 0.0));
        h.steps(2);
        h.key(Key::I);
        for k in 1..=6 {
            h.move_to(c + vec2(60.0 - 4.0 * k as f32, 0.0));
        }
        h.steps(2);
        let label = h.st.gizmo_readout.clone();
        h.click(c + vec2(36.0, 0.0));
        h.settle();
        eprintln!("lsurfx: {label:?}");
    };
    let jm = nv / 2;
    // the rib: the middle row, its ends left flat
    let rib: Vec<(usize, usize)> = (2..nu - 2).map(|i| (i, jm)).collect();
    let boss: Vec<(usize, usize)> = vec![(2, 1), (3, 1), (2, 2), (3, 2)];
    let pocket: Vec<(usize, usize)> = vec![(nu - 4, 1), (nu - 3, 1), (nu - 4, 2), (nu - 3, 2)];
    let island: Vec<(usize, usize)> = vec![(nu / 2 - 1, nv - 3), (nu / 2, nv - 3), (nu / 2 - 1, nv - 2), (nu / 2, nv - 2)];
    let (rib_c, boss_c, pocket_c, island_c) = (centre_of(&rib), centre_of(&boss), centre_of(&pocket), centre_of(&island));
    // their places on the surface (u, v), to find them once it moved
    let uv_of = |cells: &[(usize, usize)]| {
        let mut t = [0.0f32; 2];
        let mut n = 0.0;
        for (i, j) in cells {
            for v in &m.faces[j * nu + i] {
                t[0] += bind[*v as usize][0];
                t[1] += bind[*v as usize][1];
                n += 1.0;
            }
        }
        [t[0] / n, t[1] / n]
    };
    let (island_uv, pocket_uv, boss_uv) = (uv_of(&island), uv_of(&pocket), uv_of(&boss));
    // the loop's edge: face (0, 1)'s border at u = 0 (the ring runs along u
    // through row 1, over the boss and into the pocket)
    let loop_at = {
        let q = &m.faces[nu];
        let mut vs: Vec<u32> = q.clone();
        vs.sort_by(|a, b| bind[*a as usize][0].total_cmp(&bind[*b as usize][0]));
        let e = (pts[vs[0] as usize] + pts[vs[1] as usize]) * 0.5;
        e + (face_c(0, 1) - e) * 0.2
    };
    park(h, 12);
    h.shot("lsurfx-02-poly");
    // 4. the rib: extruded 6 mm, its top's rim bevelled round (3 segments)
    pick(h, &rib);
    extrude(h, rib_c, 6.0);
    park(h, 6);
    h.shot("lsurfx-03-rib");
    let tops = h.st.poly_sel.as_ref().map(|s| s.faces.clone()).unwrap_or_default();
    let mut rim: Vec<(u32, u32)> = vec![];
    {
        let f = h.st.doc.feature(id).unwrap();
        let m = f.mesh.as_ref().unwrap();
        let mut seen: std::collections::HashMap<(u32, u32), u32> = Default::default();
        for t in &tops {
            let q = &m.faces[*t as usize];
            for k in 0..q.len() {
                let (a, b) = (q[k], q[(k + 1) % q.len()]);
                *seen.entry((a.min(b), a.max(b))).or_default() += 1;
            }
        }
        rim.extend(seen.into_iter().filter(|(_, n)| *n == 1).map(|(e, _)| e));
        rim.sort();
    }
    eprintln!("lsurfx: rib top {} faces, rim {} edges", tops.len(), rim.len());
    h.st.sel_mode = SelMode::Edge;
    h.st.poly_sel = Some(PolySel { id, edges: rim, ..Default::default() });
    let start = h.screen_of(rib_c + Vec3::Y * 6.0) + vec2(120.0, 80.0);
    h.move_to(start);
    h.steps(2);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    h.key(Key::C);
    let (w0, mpp) = h.st.poly_bevel.as_ref().map(|b| (b.w0, b.mm_per_pt)).unwrap_or((0.5, 0.2));
    let to = start + vec2(((1.6 - w0) / mpp).max(0.0), 0.0);
    for k in 1..=6 {
        h.move_to(start + (to - start) * (k as f32 / 6.0));
    }
    h.steps(2);
    h.shot("lsurfx-04-rib-bevel-live");
    h.click(to);
    h.steps(3);
    let b = h.st.poly_bevel.clone();
    eprintln!("lsurfx: bevel made {:?} segments {:?} chamfer {:?} faces {:?}", b.as_ref().map(|b| b.made), b.as_ref().map(|b| b.segments), b.as_ref().map(|b| b.chamfer), b.as_ref().map(|b| b.faces.len()));
    h.st.poly_sel = None;
    // 5. the stepped boss: 4 faces out 5 mm, their top inset, out 3 more
    pick(h, &boss);
    extrude(h, boss_c, 5.0);
    inset(h, boss_c + Vec3::Y * 5.0);
    extrude(h, boss_c + Vec3::Y * 5.0, 3.0);
    // 6. the pocket: inset, then 4 mm in
    pick(h, &pocket);
    inset(h, pocket_c);
    extrude(h, pocket_c, -4.0);
    // 7. the island: out 4 mm
    pick(h, &island);
    extrude(h, island_c, 4.0);
    h.st.poly_sel = None;
    park(h, 6);
    h.shot("lsurfx-05-details");
    // 8. an edge loop (Ctrl + R) along row 1: over the boss, into the pocket
    top(h);
    h.key(Key::Num2);
    h.hold(Modifiers::CTRL);
    h.key(Key::R);
    h.hold(Modifiers::NONE);
    let la = h.screen_of(loop_at);
    h.move_to(la);
    h.steps(3);
    view(h);
    h.move_to(h.screen_of(loop_at));
    h.steps(3);
    h.shot("lsurfx-06-loop-preview");
    let faces_before = h.st.doc.feature(id).unwrap().mesh.as_ref().unwrap().faces.len();
    h.click(h.screen_of(loop_at));
    h.steps(3);
    h.key(Key::Q);
    h.st.tool = Tool::Select;
    let faces_after = h.st.doc.feature(id).unwrap().mesh.as_ref().unwrap().faces.len();
    eprintln!("lsurfx: loop: {faces_before} -> {faces_after} faces");
    park(h, 6);
    h.shot("lsurfx-07-loop");
    h.st.poly_sel = None;
    h.key(Key::Num4);
    h.st.selection.clear();
    park(h, 6);
    h.shot("lsurfx-08-poly-done");
    // 9. NURBS: the layer bound again, its details riding on the surface
    h.st.set_patch_state(id, PatchState::Nurbs);
    h.key(Key::Num4);
    h.st.selection = vec![id];
    park(h, 14);
    h.shot("lsurfx-09-nurbs");
    {
        let f = h.st.doc.feature(id).unwrap();
        let m = f.mesh.as_ref().unwrap();
        let p = m.patch.as_ref().unwrap();
        eprintln!("lsurfx: layer {} points, {} faces, {} off the surface, bound off {:.4}", m.verts.len(), m.faces.len(), p.off_surface().iter().filter(|o| **o).count(), nurbs_app::linked::bound_off(f));
    }
    // 10. the contour pulled far: a front corner up 24, the opposite back
    //     corner down 14, a back tangent out 18 in plan (scripted), the
    //     front's middle up again
    h.key(Key::Num1);
    h.key(Key::W);
    h.st.selection = vec![id];
    h.steps(2);
    let c = cv(h);
    let corners = [0usize, 3, 12, 15];
    // the front-left corner (the front-right one sits under the help box)
    let fr = corners.into_iter().max_by(|a, b| (c[*a].z - c[*a].x).total_cmp(&(c[*b].z - c[*b].x))).unwrap();
    let bl = corners.into_iter().min_by(|a, b| (c[*a].z + c[*a].x).total_cmp(&(c[*b].z + c[*b].x))).unwrap();
    lift(h, fr, 22.0);
    lift(h, bl, -14.0);
    h.st.move_patch_points(id, &[back[1]], Vec3::new(0.0, 0.0, -18.0));
    lift(h, front[0], 8.0);
    park(h, 4);
    h.shot("lsurfx-10-contour");
    h.key(Key::Num4);
    h.st.selection = vec![id];
    park(h, 14);
    h.shot("lsurfx-11-follows");
    h.st.selection.clear();
    park(h, 10);
    h.shot("lsurfx-12-follows-plain");
    // 11. carved on the surface: a slot across the rib (Cube), a hole through
    //     the island, one through the pocket's floor (Cylinders)
    let surface_at = |h: &Harness, p: Vec3| {
        // the layer's point under p seen from above
        let f = h.st.doc.feature(id).unwrap();
        let pts = nurbs_app::meshes::world_points(f);
        let near = pts.iter().copied().min_by(|a, b| (a.x - p.x).hypot(a.z - p.z).total_cmp(&(b.x - p.x).hypot(b.z - p.z))).unwrap();
        Vec3::new(p.x, near.y, p.z)
    };
    h.st.selection.clear();
    h.st.mode = Op::Carve;
    let make = |h: &mut Harness, kind: PrimKind, a3: Vec3, b3: Vec3, up: f32| {
        h.st.tool = Tool::Create(kind);
        let a = h.screen_of(a3);
        let b = h.screen_of(b3);
        h.move_to(a);
        h.steps(2);
        h.drag(a, b, 10, true);
        let t = h.screen_of(b3 + Vec3::Y * up);
        h.move_to(t);
        h.settle();
        h.click(t);
        h.settle();
        h.st.tool = Tool::Select;
        let f = h.st.doc.features.last().unwrap();
        eprintln!("lsurfx: {:?} {:?} {:?} at {:?}", f.name, f.op, f.prim, f.origin);
    };
    // the rib's middle, now where the surface took it
    let rib_now = {
        let f = h.st.doc.feature(id).unwrap();
        let m = f.mesh.as_ref().unwrap();
        let p = m.patch.as_ref().unwrap();
        let cvm = p.cvs(nurbs_app::meshes::size(f));
        let x = nurbs_app::linked::to_world(f);
        let u = 0.5 + 0.5 / nu as f32;
        let v = (jm as f32 + 0.5) / nv as f32;
        let mid = x.transform_point3(nurbs_kernel::patch::eval(&cvm, u, v).0);
        let across = x.transform_point3(nurbs_kernel::patch::eval(&cvm, u, v + 2.2 / nv as f32).0);
        (mid, across)
    };
    let on_now = |h: &Harness, u: f32, v: f32| {
        let f = h.st.doc.feature(id).unwrap();
        let p = f.mesh.as_ref().unwrap().patch.as_ref().unwrap();
        let cvm = p.cvs(nurbs_app::meshes::size(f));
        nurbs_app::linked::to_world(f).transform_point3(nurbs_kernel::patch::eval(&cvm, u, v).0)
    };
    let dir = (rib_now.1 - rib_now.0).normalize();
    let a3 = surface_at(h, rib_now.0 - dir * 16.0 - Vec3::new(5.0, 0.0, 0.0));
    let b3 = Vec3::new(a3.x + 10.0, a3.y, a3.z + 32.0 * dir.z.signum());
    make(h, PrimKind::Box, a3, b3, 28.0);
    let island_now = on_now(h, island_uv[0], island_uv[1]);
    make(h, PrimKind::Cylinder, island_now, island_now + Vec3::new(4.5, 0.0, 0.0), 26.0);
    let pocket_now = on_now(h, pocket_uv[0], pocket_uv[1]);
    make(h, PrimKind::Cylinder, pocket_now, pocket_now + Vec3::new(3.0, 0.0, 0.0), 26.0);
    h.st.mode = Op::Add;
    h.st.selection.clear();
    park(h, 14);
    h.shot("lsurfx-13-carved-nurbs");
    h.st.set_patch_state(id, PatchState::Poly);
    h.st.selection.clear();
    park(h, 14);
    h.shot("lsurfx-14-carved-poly");
    // 12. close-ups, nothing selected, both states
    let close = |h: &mut Harness, at: Vec3, yaw: f32, pitch: f32, dist: f32| {
        h.st.camera.yaw = yaw;
        h.st.camera.pitch = pitch;
        h.st.camera.target = at;
        h.st.camera.dist = dist;
        h.steps(10);
    };
    let rib_close = surface_at(h, rib_now.0);
    let boss_now = on_now(h, boss_uv[0], boss_uv[1]);
    for (name, at, yaw, pitch, dist) in [("rib", rib_close, 0.7f32, 0.55f32, 90.0f32), ("boss", boss_now, -0.6, 0.6, 70.0), ("pocket", pocket_now, 0.4, 0.85, 60.0), ("island", island_now, 2.6, 0.6, 70.0)] {
        h.st.set_patch_state(id, PatchState::Poly);
        h.st.selection.clear();
        close(h, at, yaw, pitch, dist);
        h.shot(&format!("lsurfx-15-{name}-poly"));
        h.st.set_patch_state(id, PatchState::Nurbs);
        h.st.selection.clear();
        h.steps(8);
        h.shot(&format!("lsurfx-16-{name}-nurbs"));
    }
    // 13. from below and from the back side
    close(h, Vec3::new(0.0, 4.0, 0.0), 3.6, -0.35, 240.0);
    h.shot("lsurfx-17-below-nurbs");
    close(h, Vec3::new(0.0, 4.0, 0.0), 3.4, 0.5, 250.0);
    h.shot("lsurfx-18-back-nurbs");
    h.st.set_patch_state(id, PatchState::Poly);
    h.st.selection.clear();
    h.steps(8);
    h.shot("lsurfx-18-back-poly");
    eprintln!("lsurfx: undo {:?}", h.st.undo_labels().iter().rev().take(12).collect::<Vec<_>>());
}

/// The Studio interface (Settings › Interface, the mock-up D3 of 22 nov.):
/// on the iPad, the scene on the left, the inspector on the right, the
/// dock at the bottom; a shape picked by the Pencil (its sizes on the
/// part, the action pill), two edges and their Round, the Soft (SDF) tab,
/// the light theme, then the PC.
/// The Studio interface on the iPad (Romain, 22 nov., 17 h 54: "ADD et
/// SUBB mode … semblait pas fonctionner"): Build / Dig in Crisp and Add /
/// Carve in Soft, all by Pencil taps on the dock; then the navigation
/// column (Zoom, Pan, the cube) dragged by the Pencil.
fn studio_ops(h: &mut Harness) {
    use egui::{Id, LayerId, Order};
    use nurbs_app::touch::Phase;
    let (w0, p0) = (h.size, h.ppp);
    h.size = [1194.0, 834.0];
    h.ppp = 2.0;
    fn tap(h: &mut Harness, p: Pos2) {
        h.touch(41, Phase::Start, p, true);
        h.touch(41, Phase::End, p, true);
        h.steps(3);
    }
    fn pdrag(h: &mut Harness, a: Pos2, b: Pos2) {
        h.touch(42, Phase::Start, a, true);
        for i in 1..=20 {
            h.touch(42, Phase::Move, a + (b - a) * (i as f32 / 20.0), true);
        }
        h.touch(42, Phase::End, b, true);
        h.steps(3);
    }
    fn dock(h: &Harness, w: f32, hgt: f32) -> Vec<Rect> {
        let layer = LayerId::new(Order::Middle, Id::new("s-dock"));
        let mut v: Vec<Rect> = h.ctx.viewport(|v| v.prev_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect());
        v.retain(|r| (r.width() - w).abs() < 0.6 && (r.height() - hgt).abs() < 0.6);
        v.sort_by(|a, b| (a.min.x, a.min.y).partial_cmp(&(b.min.x, b.min.y)).unwrap());
        v.dedup();
        v
    }
    fn report(h: &Harness, what: &str) {
        let m = h.st.model.as_ref();
        eprintln!(
            "studio-ops: {what}: mode {:?}, tool {:?}, selection {:?}, features {:?}, model faces {}, errors {:?}",
            h.st.mode,
            h.st.tool,
            h.st.selection,
            h.st.doc.features.iter().map(|f| (f.id, f.name.clone(), f.op)).collect::<Vec<_>>(),
            m.map(|m| m.faces.len()).unwrap_or(0),
            m.map(|m| m.errors.clone()).unwrap_or_default()
        );
    }
    h.reset(Doc::default(), "Untitled");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.st.settings.studio = true;
    h.steps(4);
    let bd = dock(h, 68.0, 31.0);
    let btn = dock(h, 66.0, 72.0);
    eprintln!("studio-ops: {} Build / Dig, {} dock buttons", bd.len(), btn.len());
    if bd.len() < 2 || btn.len() < 2 {
        return;
    }
    // (Crisp's dock begins with the modes' square, then Block)
    let block = btn[0].center();
    // Build: Block, Block again (the 20 mm block at once)
    tap(h, block);
    tap(h, block);
    h.settle();
    report(h, "Build, Block twice");
    h.shot("studio-ops/ops-01-block");
    // Dig, then Block twice: drilled through the block picked
    tap(h, bd[1].center());
    h.settle();
    report(h, "Dig tapped with the block picked");
    h.shot("studio-ops/ops-02-dig-tapped");
    tap(h, bd[0].center());
    h.settle();
    report(h, "Build tapped again");
    // nothing picked, Dig, then Block twice with the block picked again
    h.st.selection.clear();
    h.steps(2);
    tap(h, bd[1].center());
    h.steps(2);
    report(h, "Dig with nothing picked");
    let first = h.st.doc.features.first().map(|f| f.id);
    if let Some(id) = first {
        h.st.selection = vec![id];
    }
    h.steps(2);
    report(h, "the block picked again");
    tap(h, block);
    tap(h, block);
    h.settle();
    report(h, "Dig, Block twice");
    h.shot("studio-ops/ops-03-dug");
    // the selection modes' square: Edges, then Faces, then Object
    let sm = dock(h, 37.0, 31.0);
    eprintln!("studio-ops: {} selection modes", sm.len());
    if sm.len() == 4 {
        tap(h, sm[2].center());
        eprintln!("studio-ops: mode after Edges: {:?}", h.st.sel_mode);
        h.steps(3);
        h.shot("studio-ops/ops-03b-edges-mode");
        tap(h, sm[3].center());
        eprintln!("studio-ops: mode after Faces: {:?}", h.st.sel_mode);
        tap(h, sm[1].center());
        eprintln!("studio-ops: mode after Points: {:?}", h.st.sel_mode);
        tap(h, sm[0].center());
        eprintln!("studio-ops: mode after Object: {:?}", h.st.sel_mode);
    }
    // Soft: a Ball, Carve, a Bean
    h.st.set_workspace(nurbs_app::workspace::Workspace::Sdf);
    h.steps(4);
    let modes = dock(h, 60.0, 64.0);
    let soft = dock(h, 66.0, 72.0);
    eprintln!("studio-ops: Soft: {} modes, {} buttons", modes.len(), soft.len());
    let sdf_report = |h: &Harness, what: &str| {
        let info = h.st.sdf_picked().and_then(|(f, n)| nurbs_app::sdf::scene_of(f).map(|s| (nurbs_kernel::mesh::sdf_shapes(s).iter().map(|x| (s.node(*x).map(|nd| nd.name.clone()), s.node(*x).map(|nd| nd.combine.mode))).collect::<Vec<_>>(), n)));
        let tris: usize = h.st.doc.features.iter().filter_map(|f| f.mesh.as_ref()).map(|m| m.faces.len()).sum();
        eprintln!("studio-ops: Soft {what}: mode {:?}, shapes {:?}, mesh faces {tris}", h.st.sdf.mode, info);
    };
    if modes.len() >= 2 && soft.len() >= 5 {
        tap(h, soft[1].center()); // Ball
        h.steps(30);
        sdf_report(h, "Ball");
        tap(h, modes[1].center()); // Carve
        h.steps(30);
        sdf_report(h, "Carve tapped with the ball picked");
        h.shot("studio-ops/ops-04-soft-carve-tapped");
        tap(h, modes[0].center()); // Add back
        h.steps(10);
        h.st.sdf_sel = h.st.sdf_sel.map(|(f, _)| (f, 0)).filter(|_| false);
        h.steps(4);
        tap(h, modes[1].center()); // Carve, nothing picked
        h.steps(4);
        tap(h, soft[4].center()); // Bean
        h.steps(60);
        sdf_report(h, "Carve then Bean");
        h.shot("studio-ops/ops-05-soft-bean-carved");
    }
    // the navigation column, the Pencil alone
    h.st.set_workspace(nurbs_app::workspace::Workspace::Forme);
    h.st.selection.clear();
    h.steps(4);
    h.shot("studio-ops/nav-01");
    let cam0 = h.st.camera;
    if let (Some(cube), Some([z, p])) = (h.ctx.data(|d| d.get_temp::<Rect>(Id::new("s-nav-cube"))), h.ctx.data(|d| d.get_temp::<[Rect; 2]>(Id::new("s-nav-rects")))) {
        pdrag(h, cube.center(), cube.center() + egui::vec2(-90.0, 30.0));
        eprintln!("studio-ops: cube dragged: yaw {:.3} -> {:.3}, pitch {:.3} -> {:.3}", cam0.yaw, h.st.camera.yaw, cam0.pitch, h.st.camera.pitch);
        h.shot("studio-ops/nav-02-turned");
        let d0 = h.st.camera.dist;
        pdrag(h, z.center(), z.center() + egui::vec2(0.0, -70.0));
        eprintln!("studio-ops: Zoom dragged up: dist {d0:.1} -> {:.1}", h.st.camera.dist);
        h.shot("studio-ops/nav-03-zoomed");
        let t0 = h.st.camera.target;
        pdrag(h, p.center(), p.center() + egui::vec2(-110.0, -40.0));
        eprintln!("studio-ops: Pan dragged: target {t0:?} -> {:?}", h.st.camera.target);
        h.shot("studio-ops/nav-04-panned");
        let fwd = -h.st.camera.dir();
        let right = fwd.cross(Vec3::Y).normalize();
        let up = right.cross(fwd).normalize();
        tap(h, cube.center() + egui::vec2(Vec3::Y.dot(right), -Vec3::Y.dot(up)) * 10.5);
        h.settle();
        eprintln!("studio-ops: top face tapped: {:?}", h.st.camera.preset_of());
        h.shot("studio-ops/nav-05-top");
        tap(h, egui::pos2(cube.center().x, cube.max.y + 32.0));
        h.settle();
        h.shot("studio-ops/nav-06-framed");
    }
    h.size = w0;
    h.ppp = p0;
}

fn ipad_studio(h: &mut Harness) {
    use egui::{Id, LayerId, Order};
    use nurbs_app::touch::Phase;
    let (w0, p0) = (h.size, h.ppp);
    h.size = std::env::var("FORME_IPAD_SIZE").ok().and_then(|s| { let v: Vec<f32> = s.split('x').filter_map(|x| x.parse().ok()).collect(); (v.len() == 2).then(|| [v[0], v[1]]) }).unwrap_or([1366.0, 1024.0]);
    h.ppp = 2.0;
    fn tap(h: &mut Harness, p: Pos2, pencil: bool) {
        h.touch(31, Phase::Start, p, pencil);
        h.touch(31, Phase::End, p, pencil);
        h.steps(3);
    }
    fn widgets(h: &Harness, area: &str, order: Order) -> Vec<Rect> {
        let layer = LayerId::new(order, Id::new(area));
        h.ctx.viewport(|v| {
            let w = &v.this_pass.widgets;
            let mut out: Vec<Rect> = w.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
            if out.is_empty() {
                out = v.prev_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
            }
            out
        })
    }
    let mut d = test_part();
    let boss = d.features.iter().find(|f| f.name == "Boss").unwrap().id;
    let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
    d.add_round(1.5, false, vec![EdgeRef { faces: [tag(boss, 0), tag(boss, 1)], at: DVec3::new(17.0, 30.0, 0.0) }]);
    h.reset(d, "Test part");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.st.settings.studio = true;
    h.steps(3);
    h.st.frame_all();
    h.settle();
    h.shot("ipad-studio/studio-01-layout");
    // the Pencil taps the block: the inspector, its sizes on the part, the pill
    let block_at = h.screen_of(Vec3::new(14.0, 6.0, 15.0));
    tap(h, block_at, true);
    h.settle();
    eprintln!("studio: Pencil tap on the block, selection {:?}", h.st.selection);
    h.steps(4);
    h.shot("ipad-studio/studio-02-shape");
    // a + on the inspector's first size (40 × 40 steps)
    let plus: Vec<Rect> = widgets(h, "s-insp", Order::Middle).into_iter().filter(|r| (r.width() - 40.0).abs() < 0.6 && (r.height() - 40.0).abs() < 0.6).collect();
    eprintln!("studio: {} − / + buttons in the inspector", plus.len());
    if plus.len() >= 2 {
        let before = h.st.doc.feature(h.st.selection.first().copied().unwrap_or(boss)).map(|f| f.prim.clone());
        tap(h, plus[1].center(), true);
        h.settle();
        eprintln!("studio: + on Width: {:?} -> {:?}", before, h.st.selection.first().and_then(|id| h.st.doc.feature(*id)).map(|f| f.prim.clone()));
    }
    // the dock: its buttons (66 × 72)
    let dock: Vec<Rect> = widgets(h, "s-dock", Order::Middle).into_iter().filter(|r| (r.width() - 66.0).abs() < 0.6 && (r.height() - 72.0).abs() < 0.6).collect();
    eprintln!("studio: {} dock buttons", dock.len());
    // two edges picked by the Pencil (Edge mode), their Round
    h.st.selection.clear();
    h.st.set_sel_mode(SelMode::Edge);
    h.steps(2);
    for p in [Vec3::new(14.0, 20.0, 15.0), Vec3::new(20.0, 20.0, 8.0)] {
        let at = h.screen_of(p);
        h.hold(Modifiers::SHIFT);
        tap(h, at, true);
        h.hold(Modifiers::NONE);
    }
    eprintln!("studio: mode {:?}, {} edges picked", h.st.sel_mode, h.st.edge_sel.len());
    h.steps(4);
    h.shot("ipad-studio/studio-03-edges");
    // the pill's Round: the fillet, its size in the inspector
    let pill: Vec<Rect> = widgets(h, "s-pill", Order::Middle).into_iter().filter(|r| (r.height() - 44.0).abs() < 0.6).collect();
    eprintln!("studio: {} buttons in the pill", pill.len());
    if let Some(r) = pill.first().copied() {
        tap(h, r.center(), true);
        h.settle();
    }
    eprintln!("studio: after Round, {} features, selection {:?}", h.st.doc.features.len(), h.st.selection);
    h.steps(4);
    h.shot("ipad-studio/studio-04-round");
    // the dock's fly-out (Shapes)
    if let Some(r) = h.ctx.data(|d| d.get_temp::<Rect>(Id::new("s-shapes-btn"))) {
        h.st.selection.clear();
        h.st.edge_sel.clear();
        h.st.set_sel_mode(SelMode::Object);
        tap(h, r.center(), true);
        h.steps(8);
        h.shot("ipad-studio/studio-05-shapes");
        tap(h, r.center(), true);
        h.steps(2);
    }
    // the Soft (SDF) tab: a rounded box, a ball blended on it, a tube carved
    h.reset(Doc::default(), "Soft part");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.st.settings.studio = true;
    h.steps(3);
    let tabs: Vec<Rect> = widgets(h, "s-tabs", Order::Middle).into_iter().filter(|r| (r.width() - 113.0).abs() < 0.6).collect();
    eprintln!("studio: {} tabs", tabs.len());
    if tabs.len() == 2 {
        tap(h, tabs[1].center(), true);
    }
    h.steps(3);
    eprintln!("studio: workspace {:?}", h.st.workspace);
    h.key(egui::Key::B);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(24.0, 8.0, 16.0);
            s.round = 1.5;
        }
        n.transform.pos = Vec3::new(0.0, 8.0, 0.0);
    });
    h.st.sdf.blend = 9.0;
    h.key(egui::Key::O);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::splat(9.0);
        }
        n.transform.pos = Vec3::new(0.0, 17.0, 0.0);
    });
    h.st.sdf.mode = forme_core::CombineMode::Carve;
    h.st.sdf.blend = 1.0;
    h.key(egui::Key::C);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(4.0, 30.0, 0.0);
        }
        n.transform.pos = Vec3::new(0.0, 10.0, 0.0);
        n.transform.rot = glam::Quat::from_rotation_x(std::f32::consts::FRAC_PI_2);
    });
    h.st.sdf.mode = forme_core::CombineMode::Add;
    h.st.sdf_settle();
    h.st.frame_all();
    h.settle();
    h.steps(8);
    // the Pencil taps the ball
    let ball = h.screen_of(Vec3::new(4.0, 24.0, 4.0));
    tap(h, ball, true);
    h.settle();
    h.steps(6);
    eprintln!("studio: Soft, picked {:?}", h.st.sdf_sel);
    h.shot("ipad-studio/studio-06-soft");
    // the light theme (the mock-up D1's look), Soft then Crisp
    h.st.settings.light = true;
    h.steps(6);
    h.shot("ipad-studio/studio-07-soft-light");
    let tabs: Vec<Rect> = widgets(h, "s-tabs", Order::Middle).into_iter().filter(|r| (r.width() - 113.0).abs() < 0.6).collect();
    if tabs.len() == 2 {
        tap(h, tabs[0].center(), true);
    }
    h.reset(test_part(), "Test part");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.st.settings.studio = true;
    h.st.settings.light = true;
    h.steps(3);
    h.st.frame_all();
    h.settle();
    let block_at = h.screen_of(Vec3::new(14.0, 6.0, 15.0));
    tap(h, block_at, true);
    h.settle();
    h.steps(4);
    h.shot("ipad-studio/studio-08-crisp-light");
    // the PC: the same layout, a mouse
    h.st.settings.light = false;
    h.st.touch.on = false;
    h.size = w0;
    h.ppp = p0;
    h.steps(4);
    h.st.frame_all();
    h.settle();
    h.steps(4);
    h.shot("ipad-studio/studio-09-pc");
    h.st.settings.studio = false;
    h.st.manual_only = false;
    h.steps(2);
}

/// The iPad as Romain opened it (22 nov., 14 h 51, his capture): a first
/// launch, nothing in the scene, the Soft tab, Bean from the dock; at the
/// size the window had then (1600 × 900, the PC's) and at the iPad Pro 11"'s
/// own (1194 × 834).
fn ipad_first(h: &mut Harness) {
    use egui::{Id, LayerId, Order};
    use nurbs_app::touch::Phase;
    fn tap(h: &mut Harness, p: Pos2) {
        h.touch(31, Phase::Start, p, true);
        h.touch(31, Phase::End, p, true);
        h.steps(3);
    }
    fn widgets(h: &Harness, area: &str) -> Vec<Rect> {
        let layer = LayerId::new(Order::Middle, Id::new(area));
        h.ctx.viewport(|v| {
            let w = &v.this_pass.widgets;
            let mut out: Vec<Rect> = w.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
            if out.is_empty() {
                out = v.prev_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
            }
            out
        })
    }
    let (w0, p0) = (h.size, h.ppp);
    for (name, size) in [("1600x900", [1600.0, 900.0]), ("11in", [1194.0, 834.0])] {
        h.size = size;
        h.ppp = 2.0;
        h.reset(Doc::default(), "Untitled");
        h.st.camera = nurbs_app::camera::OrbitCamera { target: Vec3::new(0.0, 10.0, 0.0), yaw: 0.62, pitch: 0.42, dist: 160.0, ..Default::default() };
        h.st.touch.on = true;
        h.st.manual_only = true;
        h.st.settings.studio = true;
        h.steps(4);
        h.shot(&format!("ipad-first/{name}-1-empty"));
        let tabs = widgets(h, "s-tabs");
        eprintln!("first {name}: tabs {:?}", tabs);
        if let Some(r) = tabs.iter().max_by(|a, b| a.center().x.total_cmp(&b.center().x)) {
            tap(h, r.center());
        }
        h.steps(3);
        let dock = widgets(h, "s-dock");
        eprintln!("first {name}: workspace {:?}, dock {:?}", h.st.workspace, dock.iter().map(|r| (r.center().x as i32, r.center().y as i32)).collect::<Vec<_>>());
        h.shot(&format!("ipad-first/{name}-2-soft"));
        h.key(egui::Key::P);
        h.settle();
        h.steps(6);
        h.shot(&format!("ipad-first/{name}-3-bean"));
        // under the grid (Romain 14 h 56: "on voit l'HDR")
        for (k, pitch) in [-0.15f32, -0.5].iter().enumerate() {
            h.st.camera.pitch = *pitch;
            h.steps(3);
            h.shot(&format!("ipad-first/{name}-4-under{k}"));
        }
        h.st.camera.pitch = 0.42;
        h.steps(2);
        // the change of tab as the iPad has it (its animation on)
        if name == "11in" {
            h.st.settings.tab_anim = true;
            let tabs = widgets(h, "s-tabs");
            if let Some(r) = tabs.iter().filter(|r| r.width() < 200.0).min_by(|a, b| a.center().x.total_cmp(&b.center().x)) {
                h.touch(31, Phase::Start, r.center(), true);
                h.touch(31, Phase::End, r.center(), true);
            }
            for k in 0..6 {
                h.step();
                h.shot(&format!("ipad-first/{name}-5-switch{k}"));
            }
            eprintln!("first: after the tap on Crisp, workspace {:?}", h.st.workspace);
        }
    }
    h.size = w0;
    h.ppp = p0;
}

/// The mock-up D3's model in the app (Romain, 22 nov., 9 h 55: "ajouter ce
/// material vert… et aussi refaire le même modèle pour voir"): the Bean
/// lamp, an SDF object of a ball, a bean blended on at 9 mm and a hole
/// carved in the ball's top, in the seventh material (Mint); beside it the
/// Lantern (a block and 5 operations) and the Stand (a tube and 2), as in
/// the mock-up's scene list. The Studio interface on the iPad, dark, the
/// Soft tab, the bean picked by the Pencil.
fn studio_lamp(h: &mut Harness) {
    use forme_core::{CombineMode, NodeSpec, PrimKind as SdfPrim, Shape};
    use nurbs_app::touch::Phase;
    use nurbs_kernel::mesh::{MeshKind, SdfModel};
    let (w0, p0) = (h.size, h.ppp);
    h.size = [1366.0, 1024.0];
    h.ppp = 2.0;
    let mut d = Doc::default();
    // the lamp
    let ball_c = Vec3::new(0.0, 28.0, 0.0);
    let bean_u = Vec3::new(0.14, 0.0, -0.99).normalize();
    let bean_a = Vec3::new(39.0, 13.0, -9.0);
    let bean_half = 18.0;
    let lamp = d.add_mesh(MeshKind::Sdf, &[], vec![], DVec3::ZERO, DQuat::IDENTITY, "Bean lamp");
    let mut bean_node = 0;
    {
        let f = d.feature_mut(lamp).unwrap();
        f.origin = DVec3::ZERO;
        f.material = 6;
        let mut model = SdfModel::new();
        let sc = &mut model.scene;
        let root = sc.root;
        let mut ball = Shape::new(SdfPrim::Sphere);
        ball.size = Vec3::splat(28.0);
        sc.add(root, NodeSpec::shape("Ball", ball).at(ball_c));
        let mut bean = Shape::new(SdfPrim::Capsule);
        bean.size = Vec3::new(13.0, bean_half, 0.0);
        bean_node = sc.add(root, NodeSpec::shape("Bean", bean).at(bean_a + bean_u * bean_half).rot(glam::Quat::from_rotation_arc(Vec3::Y, bean_u)).mode(CombineMode::Add).blend(9.0));
        let mut hole = Shape::new(SdfPrim::Cylinder);
        hole.size = Vec3::new(10.0, 11.0, 0.0);
        // its rim rounded (Romain 22 nov., 10 h 32: "un fillet au niveau du trou")
        sc.add(root, NodeSpec::shape("Hole", hole).at(Vec3::new(3.0, 47.0, 3.0)).mode(CombineMode::Carve).blend(4.0));
        f.mesh.as_mut().unwrap().make_mut().sdf = Some(model);
    }
    // the Lantern: a block, its upright edges and its top rounded, three
    // sides sunk in (5 operations)
    let lo = DVec3::new(-250.0, 0.0, 60.0);
    let lantern = d.add(Op::Add, Prim::Box { x: 30.0, y: 46.0, z: 30.0 }, lo, DQuat::IDENTITY);
    d.feature_mut(lantern).unwrap().name = "Lantern".into();
    let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
    let at = |x: f64, y: f64, z: f64| lo + DVec3::new(x, y, z);
    d.add_round(
        4.0,
        false,
        vec![
            EdgeRef { faces: [tag(lantern, 0), tag(lantern, 4)], at: at(15.0, 23.0, 15.0) },
            EdgeRef { faces: [tag(lantern, 0), tag(lantern, 5)], at: at(15.0, 23.0, -15.0) },
            EdgeRef { faces: [tag(lantern, 1), tag(lantern, 4)], at: at(-15.0, 23.0, 15.0) },
            EdgeRef { faces: [tag(lantern, 1), tag(lantern, 5)], at: at(-15.0, 23.0, -15.0) },
        ],
    );
    d.add_round(2.0, false, vec![EdgeRef { faces: [tag(lantern, 2), tag(lantern, 4)], at: at(0.0, 46.0, 15.0) }]);
    for (sub, p) in [(4u16, at(0.0, 22.0, 15.0)), (0, at(15.0, 22.0, 0.0)), (1, at(-15.0, 22.0, 0.0))] {
        d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: tag(lantern, sub), at: p }, inset: 5.0, depth: -3.0, keep: false, draft: 0.0 });
    }
    // the Stand: a disc, its rim rounded and a post pulled up from its top
    let so = DVec3::new(-220.0, 0.0, 140.0);
    let stand = d.add(Op::Add, Prim::Cylinder { radius: 18.0, height: 6.0 }, so, DQuat::IDENTITY);
    d.feature_mut(stand).unwrap().name = "Stand".into();
    d.add_round(2.0, false, vec![EdgeRef { faces: [tag(stand, 0), tag(stand, 1)], at: so + DVec3::new(18.0, 6.0, 0.0) }]);
    d.add_push(nurbs_kernel::doc::Push { face: nurbs_kernel::FaceRef { tag: tag(stand, 1), at: so + DVec3::new(0.0, 6.0, 0.0) }, inset: 10.0, depth: 14.0, keep: false, draft: 0.0 });
    h.reset(d, "Bean lamp");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.st.settings.studio = true;
    h.st.set_workspace(nurbs_app::workspace::Workspace::Sdf);
    h.st.sdf_settle();
    h.steps(3);
    h.settle();
    // the whole scene first
    h.st.frame_all();
    h.settle();
    h.steps(6);
    h.shot("ipad-studio/lamp-01-scene");
    // the mock-up's view: the lamp alone, from the front right, above, the
    // ball where the mock-up has it (its centre at 590, 470, 140 across)
    h.st.camera.target = Vec3::new(22.0, 18.0, -14.0);
    h.st.camera.yaw = 0.45;
    h.st.camera.pitch = 0.47;
    h.st.camera.dist = 400.0;
    h.steps(2);
    for _ in 0..4 {
        let p = h.screen_of(ball_c);
        let (right, up) = (h.st.camera.dir().cross(Vec3::Y).normalize(), Vec3::Y);
        let (pr, pu) = (h.screen_of(ball_c - right), h.screen_of(ball_c + up));
        let (jr, ju) = (pr - p, pu - p);
        let e = pos2(590.0, 470.0) - p;
        // e = a jr + b ju
        let det = jr.x * ju.y - jr.y * ju.x;
        let (a, b) = ((e.x * ju.y - e.y * ju.x) / det, (jr.x * e.y - jr.y * e.x) / det);
        h.st.camera.target -= -right * a + up * b;
        h.steps(1);
    }
    eprintln!("lamp: ball at {:?}, camera {:?}", h.screen_of(ball_c), h.st.camera.target);
    h.steps(6);
    h.shot("ipad-studio/lamp-02-view");
    // the Pencil taps the bean: its outline, the gizmo, the blend, the pill
    let bean_at = h.screen_of(bean_a + bean_u * (bean_half + 8.0) + Vec3::Y * 12.0);
    h.touch(31, Phase::Start, bean_at, true);
    h.touch(31, Phase::End, bean_at, true);
    h.steps(3);
    h.settle();
    h.steps(6);
    eprintln!("lamp: picked {:?} (bean {bean_node})", h.st.sdf_sel);
    h.shot("ipad-studio/lamp-03-bean");
    // the light theme
    h.st.settings.light = true;
    h.steps(6);
    h.shot("ipad-studio/lamp-04-light");
    h.st.settings.light = false;
    h.st.settings.studio = false;
    h.st.manual_only = false;
    h.st.touch.on = false;
    h.size = w0;
    h.ppp = p0;
    h.steps(2);
}

/// The SDF mesh's quality (Romain 22 nov., 18 h 37, his iPad: "En SDF
/// c'est pas ultra qualité la résolution", a ball with a hole carved
/// sharp, its rim jagged): a ball Ø 60 with a tube carved sharp, one with a
/// 2 mm blend, close up, coarse then fine.
fn sdf_quality(h: &mut Harness) {
    use forme_core::{CombineMode, NodeSpec, PrimKind as SdfPrim, Shape};
    use nurbs_kernel::mesh::{MeshKind, SdfModel};
    let (w0, p0) = (h.size, h.ppp);
    h.size = [1194.0, 834.0];
    h.ppp = 2.0;
    let mut d = Doc::default();
    for (k, blend) in [(0, 0.0f32), (1, 2.0)] {
        let x = k as f64 * 80.0;
        let id = d.add_mesh(MeshKind::Sdf, &[], vec![], DVec3::new(x, 0.0, 0.0), DQuat::IDENTITY, "SDF object");
        let f = d.feature_mut(id).unwrap();
        f.origin = DVec3::new(x, 0.0, 0.0);
        let mut model = SdfModel::new();
        let sc = &mut model.scene;
        let root = sc.root;
        let mut ball = Shape::new(SdfPrim::Sphere);
        ball.size = Vec3::splat(30.0);
        sc.add(root, NodeSpec::shape("Ball", ball).at(Vec3::new(0.0, 30.0, 0.0)));
        let mut hole = Shape::new(SdfPrim::Cylinder);
        hole.size = Vec3::new(17.0, 14.0, 0.0);
        let u = Vec3::new(0.35, 0.3, 1.0).normalize();
        sc.add(root, NodeSpec::shape("Hole", hole).at(Vec3::new(0.0, 30.0, 0.0) + u * 28.0).rot(glam::Quat::from_rotation_arc(Vec3::Y, u)).mode(CombineMode::Carve).blend(blend));
        f.mesh.as_mut().unwrap().make_mut().sdf = Some(model);
    }
    h.reset(d, "SDF quality");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.st.settings.studio = true;
    h.st.set_workspace(nurbs_app::workspace::Workspace::Sdf);
    // coarse: the meshing made at once, before the fine one comes
    h.st.sdf_tick();
    h.st.camera.target = Vec3::new(40.0, 30.0, 0.0);
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.3;
    h.st.camera.dist = 260.0;
    h.steps(1);
    h.shot("sdf-quality/q-01-coarse");
    h.st.sdf_settle();
    h.steps(3);
    let tris: Vec<usize> = h.st.doc.features.iter().filter_map(|f| f.mesh.as_ref().map(|m| m.faces.len())).collect();
    eprintln!("sdf-quality: triangles {tris:?}");
    h.shot("sdf-quality/q-02-fine");
    // close on the sharp rim
    h.st.camera.target = Vec3::new(8.0, 40.0, 22.0);
    h.st.camera.dist = 90.0;
    h.steps(3);
    h.shot("sdf-quality/q-03-rim");
    h.st.camera.target = Vec3::new(88.0, 40.0, 22.0);
    h.steps(3);
    h.shot("sdf-quality/q-04-rim-blend");
    // the resolution slider in the inspector (the object selected), Ultra
    // tapped by the Pencil
    let first = h.st.doc.features[0].id;
    h.st.selection = vec![first];
    h.st.camera.target = Vec3::new(40.0, 30.0, 0.0);
    h.st.camera.dist = 260.0;
    h.steps(4);
    h.shot("sdf-quality/q-05-slider");
    if let Some(r) = h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new("s-sdf-res"))) {
        let at = pos2(r.max.x - 14.0, r.min.y + 12.0);
        h.touch(31, nurbs_app::touch::Phase::Start, at, true);
        h.touch(31, nurbs_app::touch::Phase::End, at, true);
        h.steps(3);
    }
    eprintln!("sdf-quality: resolution {}", h.st.settings.sdf_res);
    let t = std::time::Instant::now();
    h.st.sdf_settle();
    eprintln!("sdf-quality: Ultra meshed in {:?}", t.elapsed());
    h.steps(3);
    h.shot("sdf-quality/q-06-ultra");
    h.st.selection.clear();
    h.st.camera.target = Vec3::new(8.0, 40.0, 22.0);
    h.st.camera.dist = 90.0;
    h.steps(3);
    h.shot("sdf-quality/q-07-ultra-rim");
    h.st.settings.sdf_res = 1;
    // the frame times over the view (the host measures them; set here)
    h.st.settings.show_perf = true;
    h.st.perf.add(33.0, 6.5, 9.0);
    h.st.camera.target = Vec3::new(40.0, 30.0, 0.0);
    h.st.camera.dist = 260.0;
    h.st.sdf_settle();
    h.steps(3);
    h.shot("sdf-quality/q-08-frame-times");
    h.st.settings.show_perf = false;
    h.st.settings.studio = false;
    h.st.manual_only = false;
    h.st.touch.on = false;
    h.size = w0;
    h.ppp = p0;
    h.steps(2);
}

/// The iPad (12.9", 1366 × 1024 points, 2 pixels each), the layout of the
/// mock-up of 21 nov. (`ui::tablet`): the Pencil and the fingers as
/// main.rs hands them over, the islands found by their areas' widgets.
fn ipad(h: &mut Harness) {
    use egui::{Id, Key, LayerId, Order};
    use nurbs_app::touch::Phase;
    let (w0, p0) = (h.size, h.ppp);
    h.size = [1366.0, 1024.0];
    h.ppp = 2.0;
    // a tap (the Pencil or a finger), and the clickable widgets of an area
    // (in the order they were laid out)
    fn tap(h: &mut Harness, p: Pos2, pencil: bool) {
        h.touch(31, Phase::Start, p, pencil);
        h.touch(31, Phase::End, p, pencil);
        h.steps(3);
    }
    fn widgets(h: &Harness, area: &str, order: Order) -> Vec<Rect> {
        let layer = LayerId::new(order, Id::new(area));
        h.ctx.viewport(|v| {
            let w = &v.this_pass.widgets;
            let mut out: Vec<Rect> = w.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
            if out.is_empty() {
                out = v.prev_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
            }
            out
        })
    }
    fn sized(rs: &[Rect], w: f32, hh: f32) -> Vec<Rect> {
        rs.iter().copied().filter(|r| (r.width() - w).abs() < 0.6 && (r.height() - hh).abs() < 0.6).collect()
    }
    let mut d = test_part();
    let boss = d.features.iter().find(|f| f.name == "Boss").unwrap().id;
    let tag = |f: u32, sub: u16| FaceTag { feature: f, sub }.pack();
    d.add_round(1.5, false, vec![EdgeRef { faces: [tag(boss, 0), tag(boss, 1)], at: DVec3::new(17.0, 30.0, 0.0) }]);
    h.reset(d, "Test part");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.steps(3);
    // framed in the iPad's view (the reset framed it in the PC's)
    h.st.frame_all();
    h.settle();
    h.shot("ipad/ipad-01-layout");
    // the Pencil taps the boss: its action bar, its window, its row
    let boss_at = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
    tap(h, boss_at, true);
    h.settle();
    eprintln!("ipad: Pencil tap on the boss, selection {:?}", h.st.selection);
    h.shot("ipad/ipad-02-shape");
    // its Radius typed on the keypad: 8.5
    let fields = sized(&widgets(h, "op-pop", Order::Foreground), 96.0, 36.0);
    eprintln!("ipad: {} value fields in the operation window", fields.len());
    if let Some(f) = fields.iter().min_by(|a, b| a.min.y.total_cmp(&b.min.y)).copied() {
        tap(h, f.center(), true);
        let kp = h.ctx.memory(|m| m.area_rect(Id::new("keypad-area")));
        eprintln!("ipad: keypad {:?}", kp.map(|r| r.min));
        if let Some(k) = kp {
            // the keys from the bottom: row 4 Cancel / Done, row 3 . 0 ⌫, …
            let key = |row: usize, col: usize| pos2(k.min.x + 12.0 + 36.0 + col as f32 * 80.0, k.max.y - 12.0 - 25.0 - (4 - row) as f32 * 58.0);
            tap(h, key(2, 2), true); // nothing yet: replaced… then 8
            tap(h, key(3, 2), true); // ⌫
            tap(h, key(0, 1), true); // 8
            tap(h, key(3, 0), true); // .
            tap(h, key(1, 1), true); // 5
            h.shot("ipad/ipad-03-keypad");
            tap(h, pos2(k.max.x - 12.0 - 60.0, k.max.y - 12.0 - 25.0), true); // Done
            h.settle();
            let r = h.st.doc.feature(boss).map(|f| match f.prim {
                Prim::Cylinder { radius, .. } => radius,
                _ => 0.0,
            });
            eprintln!("ipad: Boss radius after the keypad {r:?} (8.5 asked)");
        }
    }
    // the − / + steps: one + on the height
    let plus = h.ctx.viewport(|v| v.this_pass.widgets.get_layer(LayerId::new(Order::Foreground, Id::new("op-pop"))).filter(|w| w.sense.senses_click() && (w.rect.width() - 40.0).abs() < 0.6 && (w.rect.height() - 36.0).abs() < 0.6).map(|w| w.rect).collect::<Vec<_>>());
    if plus.len() >= 4 {
        let before = h.st.doc.feature(boss).map(|f| f.prim.clone());
        tap(h, plus[3].center(), true);
        h.settle();
        eprintln!("ipad: + on the second row: {:?} -> {:?}", before, h.st.doc.feature(boss).map(|f| f.prim.clone()));
    }
    h.shot("ipad/ipad-04-stepped");
    // its position and rotation, unfolded at the bottom of the sidebar
    if let Some(r) = sized(&widgets(h, "t-side", Order::Middle), 316.0 - 24.0, 48.0).first().copied() {
        tap(h, r.center(), true);
    }
    h.steps(3);
    h.shot("ipad/ipad-05-position");
    if let Some(r) = sized(&widgets(h, "t-side", Order::Middle), 316.0 - 24.0, 48.0).first().copied() {
        tap(h, r.center(), true);
    }
    // Edge mode from the top island, two edges picked by the Pencil
    let modes = sized(&widgets(h, "t-modes", Order::Middle), 64.0, 46.0);
    eprintln!("ipad: {} mode buttons", modes.len());
    if modes.len() == 4 {
        tap(h, modes[1].center(), true);
    }
    h.st.selection.clear();
    h.steps(2);
    for p in [Vec3::new(14.0, 20.0, 15.0), Vec3::new(20.0, 20.0, 8.0)] {
        let at = h.screen_of(p);
        h.hold(Modifiers::SHIFT);
        tap(h, at, true);
        h.hold(Modifiers::NONE);
    }
    eprintln!("ipad: mode {:?}, {} edges picked", h.st.sel_mode, h.st.edge_sel.len());
    h.steps(3);
    h.shot("ipad/ipad-06-edges");
    // the action bar's Fillet
    let acts: Vec<Rect> = widgets(h, "t-actions", Order::Middle).into_iter().filter(|r| (r.height() - 52.0).abs() < 0.6).collect();
    eprintln!("ipad: {} buttons in the action bar", acts.len());
    if let Some(r) = acts.first().copied() {
        tap(h, r.center(), true);
        h.settle();
    }
    eprintln!("ipad: after Fillet, {} features, selection {:?}", h.st.doc.features.len(), h.st.selection);
    h.steps(3);
    h.shot("ipad/ipad-07-fillet");
    // Object mode, the sidebar folded
    let modes = sized(&widgets(h, "t-modes", Order::Middle), 64.0, 46.0);
    if modes.len() == 4 {
        tap(h, modes[3].center(), true);
    }
    h.st.selection.clear();
    h.st.panel_visible = false;
    h.steps(3);
    h.shot("ipad/ipad-08-folded");
    h.st.panel_visible = true;
    // the view menu, the settings
    if let Some(r) = h.ctx.data(|d| d.get_temp::<Rect>(Id::new("t-view-btn"))) {
        tap(h, r.center(), true);
        h.steps(8);
        h.shot("ipad/ipad-09-view-menu");
        tap(h, r.center(), true);
    }
    if let Some(r) = h.ctx.data(|d| d.get_temp::<Rect>(Id::new("t-settings-btn"))) {
        tap(h, r.center(), true);
        h.steps(8);
        h.shot("ipad/ipad-10-settings");
        tap(h, r.center(), true);
    }
    // the dock's fly-outs: Shapes (the 3ds Max shapes, Surface, Slot) and
    // More (Shell, Mirror, Array, Align)
    for (btn, name) in [("t-curves-btn", "ipad/ipad-10b-shapes"), ("t-more-btn", "ipad/ipad-10c-more")] {
        if let Some(r) = h.ctx.data(|d| d.get_temp::<Rect>(Id::new(btn))) {
            tap(h, r.center(), true);
            h.steps(8);
            h.shot(name);
            tap(h, r.center(), true);
            h.steps(2);
        } else {
            eprintln!("ipad: no {btn}");
        }
    }
    // the Touch & Pencil sheet ("?")
    let help = pos2(h.size[0] - 16.0 - 30.0, h.size[1] - 16.0 - 30.0);
    tap(h, help, true);
    h.steps(8);
    h.shot("ipad/ipad-11-gestures");
    tap(h, help, true);
    h.steps(2);
    // a finger held still on the block: the marking menu
    let block = h.screen_of(Vec3::new(14.0, 6.0, 15.0));
    h.touch(7, Phase::Start, block, false);
    for _ in 0..40 {
        h.step();
    }
    h.touch(7, Phase::Move, block + vec2(4.0, -70.0), false);
    h.steps(20);
    h.shot("ipad/ipad-12-marking");
    h.touch(7, Phase::Cancel, block, false);
    h.steps(3);
    h.key(Key::Escape);
    // gestures: a double tap frames what is under it
    let c = pos2((h.st.view_rect[0] + h.st.view_rect[2]) * 0.5, h.st.view_rect[3] - 120.0);
    let d0 = h.st.camera.dist;
    h.st.camera.dist *= 2.0;
    let d1 = h.st.camera.dist;
    tap(h, c, false);
    tap(h, c, false);
    h.settle();
    eprintln!("ipad: double tap in empty space: distance {d0:.1} -> {d1:.1} -> {:.1} (framed all)", h.st.camera.dist);
    // the palm: the Pencil down, a finger dragged in the view turns nothing
    let yaw = h.st.camera.yaw;
    let pen = h.screen_of(Vec3::new(-14.0, 20.0, 5.0));
    h.touch(40, Phase::Start, pen, true);
    let palm = pos2(c.x - 150.0, c.y - 40.0);
    h.touch(41, Phase::Start, palm, false);
    for i in 1..=10 {
        h.touch(41, Phase::Move, palm + vec2(-12.0 * i as f32, 0.0), false);
    }
    h.touch(41, Phase::End, palm + vec2(-120.0, 0.0), false);
    h.touch(40, Phase::End, pen, true);
    h.steps(3);
    eprintln!("ipad: palm while the Pencil is down: yaw {yaw:.3} -> {:.3} (unchanged)", h.st.camera.yaw);
    // Pencil only: a finger tap on the boss picks nothing
    h.st.selection.clear();
    h.st.settings.pencil_only = true;
    h.steps(30);
    let boss_at = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
    tap(h, boss_at, false);
    h.steps(30);
    eprintln!("ipad: Pencil only, a finger tap on the boss: selection {:?} (empty)", h.st.selection);
    h.st.settings.pencil_only = false;
    tap(h, boss_at, false);
    eprintln!("ipad: a finger tap on the boss: selection {:?}", h.st.selection);
    // two-finger tap: undo
    let before = h.st.doc.features.len();
    h.touch_drag(&[(8, c), (9, c + vec2(80.0, 0.0))], &[c, c + vec2(80.0, 0.0)], 1, true);
    h.settle();
    eprintln!("ipad: two-finger tap (undo), features {before} -> {}, selection {:?} (the tap's pick undone)", h.st.doc.features.len(), h.st.selection);
    // left-handed: the dock on the left, the scene list and Shift / Ctrl
    // on the right
    h.st.settings.left_handed = true;
    h.steps(3);
    let boss_at = h.screen_of(Vec3::new(10.0, 30.0, 0.0));
    tap(h, boss_at, true);
    h.settle();
    h.steps(8);
    h.shot("ipad/ipad-13-left-handed");
    h.st.settings.left_handed = false;
    // the SDF tab: a sphere, a box blended on it, a cylinder carved
    h.reset(Doc::default(), "SDF part");
    h.st.touch.on = true;
    h.st.manual_only = true;
    h.steps(3);
    let tabs = sized(&widgets(h, "t-view", Order::Middle), 70.0, 46.0);
    eprintln!("ipad: {} tabs", tabs.len());
    if tabs.len() == 2 {
        tap(h, tabs[1].center(), true);
    }
    h.steps(3);
    eprintln!("ipad: workspace {:?}", h.st.workspace);
    h.key(Key::B);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(24.0, 8.0, 16.0);
            s.round = 1.5;
        }
        n.transform.pos = Vec3::new(0.0, 8.0, 0.0);
    });
    h.st.sdf.blend = 3.0;
    h.key(Key::O);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::splat(9.0);
        }
        n.transform.pos = Vec3::new(0.0, 17.0, 0.0);
    });
    h.st.sdf.mode = forme_core::CombineMode::Carve;
    h.st.sdf.blend = 1.0;
    h.key(Key::C);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(4.0, 30.0, 0.0);
        }
        n.transform.pos = Vec3::new(0.0, 10.0, 0.0);
        n.transform.rot = glam::Quat::from_rotation_x(std::f32::consts::FRAC_PI_2);
    });
    h.st.sdf_settle();
    h.st.frame_all();
    h.settle();
    h.steps(8);
    h.shot("ipad/ipad-14-sdf");
    h.size = w0;
    h.ppp = p0;
}

// ---------------------------------------------------------------------
// A pistol modelled in the Poly tab the box-modelling way (Romain 29 nov.:
// "une modélisation polygonale de test… comme on vient de faire avec
// NURBS mais dans l'espace Polygonale"): keys and pointer events only,
// each gesture logged with the mesh's topology checked.

/// The first Poly mesh of the document: its points (world) and faces.
fn pgun_mesh(h: &Harness) -> Option<(nurbs_kernel::FeatureId, Vec<Vec3>, Vec<Vec<u32>>)> {
    let f = h.st.doc.features.iter().find(|f| f.mesh.as_ref().map(|m| m.kind == nurbs_kernel::mesh::MeshKind::Poly).unwrap_or(false))?;
    Some((f.id, nurbs_app::meshes::world_points(f), f.mesh.as_ref()?.faces.clone()))
}

/// What is wrong with a polygon mesh's topology (empty: nothing).
fn pgun_check(pts: &[Vec3], faces: &[Vec<u32>]) -> (String, usize) {
    use std::collections::HashMap;
    let mut directed: HashMap<(u32, u32), usize> = HashMap::new();
    let mut undirected: HashMap<(u32, u32), usize> = HashMap::new();
    let (mut degenerate, mut short, mut flat_bad) = (0, 0, 0);
    let mut vol = 0.0f64;
    let size = {
        let (mut lo, mut hi) = (Vec3::splat(f32::MAX), Vec3::splat(f32::MIN));
        for p in pts {
            lo = lo.min(*p);
            hi = hi.max(*p);
        }
        (hi - lo).length().max(1e-3)
    };
    let mut used = vec![false; pts.len()];
    for f in faces {
        let mut s = f.clone();
        s.sort();
        s.dedup();
        if f.len() < 3 || s.len() != f.len() {
            degenerate += 1;
            continue;
        }
        let n = nurbs_kernel::mesh::poly_normal(pts, f).normalize_or_zero();
        let mut area = Vec3::ZERO;
        for i in 1..f.len() - 1 {
            let (a, b, c) = (pts[f[0] as usize], pts[f[i] as usize], pts[f[i + 1] as usize]);
            area += (b - a).cross(c - a);
            vol += a.as_dvec3().dot(b.as_dvec3().cross(c.as_dvec3())) / 6.0;
        }
        if area.length() < 1e-6 * size * size {
            degenerate += 1;
        }
        // a face far from flat (its points off its plane by 2 % of its size)
        if f.len() > 4 {
            let c = nurbs_kernel::mesh::poly_centre(pts, f);
            let r = f.iter().map(|v| (pts[*v as usize] - c).length()).fold(0.0f32, f32::max);
            let dev = f.iter().map(|v| (pts[*v as usize] - c).dot(n).abs()).fold(0.0f32, f32::max);
            if dev > 0.02 * r.max(1e-3) + 1e-4 {
                flat_bad += 1;
                if std::env::var("FORME_PGUN_BENT").is_ok() {
                    eprintln!("  bent {}-gon at ({:.2}, {:.2}, {:.2}) size {:.2} off its plane by {:.3}: {:?}", f.len(), c.x, c.y, c.z, r, dev, f.iter().map(|v| { let p = pts[*v as usize]; format!("({:.2},{:.2},{:.2})", p.x, p.y, p.z) }).collect::<Vec<_>>());
                }
            }
        }
        for i in 0..f.len() {
            let (a, b) = (f[i], f[(i + 1) % f.len()]);
            used[a as usize] = true;
            *directed.entry((a, b)).or_default() += 1;
            *undirected.entry((a.min(b), a.max(b))).or_default() += 1;
            if (pts[a as usize] - pts[b as usize]).length() < 1e-4 * size {
                short += 1;
            }
        }
    }
    let open = undirected.values().filter(|c| **c == 1).count();
    let nonman = undirected.values().filter(|c| **c > 2).count();
    let flips = directed.values().filter(|c| **c > 1).count();
    let unused = used.iter().filter(|u| !**u).count();
    let quads = faces.iter().filter(|f| f.len() == 4).count();
    let tris = faces.iter().filter(|f| f.len() == 3).count();
    let ngons = faces.iter().filter(|f| f.len() > 4).count();
    let mut s = format!("{} faces ({} quads, {} tris, {} n-gons), {} points, volume {:.0} mm3", faces.len(), quads, tris, ngons, pts.len(), vol);
    let mut bad = 0;
    for (n, what) in [(open, "open edges"), (nonman, "edges of 3+ faces"), (flips, "edges turned the same way twice"), (degenerate, "degenerate faces"), (short, "zero-length edges"), (unused, "points of no face"), (flat_bad, "bent n-gons")] {
        if n > 0 {
            s += &format!(", {n} {what}");
            bad += n;
        }
    }
    if vol <= 0.0 && open == 0 {
        s += ", turned inside out";
        bad += 1;
    }
    (s, bad)
}

struct PLog {
    lines: Vec<String>,
    n: usize,
    undo: usize,
    problems: usize,
}

impl PLog {
    /// One gesture done: its line in pgun.txt and a shot. `change`: the
    /// gesture should have made one undo step; `open_ok`: open edges are
    /// expected (faces deleted).
    fn note(&mut self, h: &mut Harness, what: &str, shot: &str, change: bool, open_ok: bool) {
        h.steps(3);
        self.n += 1;
        let labels = h.st.undo_labels();
        let made = labels.len() > self.undo;
        let top = labels.last().cloned().unwrap_or_default();
        self.undo = labels.len();
        let (topo, bad) = match pgun_mesh(h) {
            Some((_, p, f)) => pgun_check(&p, &f),
            None => ("no Poly mesh".into(), 1),
        };
        let toast = h.st.toast.as_ref().filter(|t| t.until > h.st.now).map(|t| format!(" | toast{}: {}", if t.warn { " WARN" } else { "" }, t.text)).unwrap_or_default();
        let bad = if open_ok && topo.contains("open edges") && !topo.contains("edges of 3+") { 0 } else { bad };
        let wrong = bad > 0 || (change && !made) || toast.contains("WARN");
        if wrong {
            self.problems += 1;
        }
        let sel = h.st.poly_sel.as_ref().map(|s| format!(" | picked {}v {}e {}f", s.verts.len(), s.edges.len(), s.faces.len())).unwrap_or_default();
        let line = format!("{}{:02} {} | {} | undo: {}{}{}", if wrong { "!! " } else { "" }, self.n, what, topo, if made { top } else { "(none)".into() }, sel, toast);
        eprintln!("PGUN {line}");
        self.lines.push(line);
        h.shot(&format!("pgun/{:02}-{shot}", self.n));
    }
}

/// The screen point of the move gizmo's arrow `axis` (0 X, 1 Y, 2 Z),
/// found by the view's own hit test along its line.
fn pgun_arrow(h: &mut Harness, axis: usize) -> Option<Pos2> {
    use nurbs_app::state::Handle;
    h.steps(2);
    let pivot = h.st.pivot()?.as_vec3();
    let c = h.screen_of(pivot);
    let d = h.screen_of(pivot + Vec3::AXES[axis] * 1.0) - c;
    let d = d / d.length().max(1e-6);
    for i in 4..200 {
        let p = c + d * i as f32;
        if nurbs_app::viewport::handle_at(&h.st, p) == Some(Handle::Axis(axis)) {
            return Some(p + d * 6.0);
        }
    }
    None
}

/// The arrow dragged by `mm` along its axis (the pointer moved on screen
/// as that many millimetres there).
fn pgun_move(h: &mut Harness, axis: usize, mm: f32) -> bool {
    let Some(a) = pgun_arrow(h, axis) else { return false };
    let pivot = h.st.pivot().unwrap().as_vec3();
    let d = h.screen_of(pivot + Vec3::AXES[axis] * mm) - h.screen_of(pivot);
    h.move_to(a);
    h.steps(2);
    h.drag(a, a + d, 14, true);
    h.steps(2);
    true
}

/// The face of the Poly mesh whose centre is nearest `at` among those
/// facing `n`: its centre.
fn pgun_face(h: &Harness, at: Vec3, n: Vec3) -> Option<Vec3> {
    let (_, p, f) = pgun_mesh(h)?;
    f.iter()
        .filter(|q| nurbs_kernel::mesh::poly_normal(&p, q).dot(n) > 0.8)
        .map(|q| nurbs_kernel::mesh::poly_centre(&p, q))
        .min_by(|a, b| (*a - at).length().total_cmp(&(*b - at).length()))
}

/// The edge of the Poly mesh whose middle is nearest `at`: its ends.
fn pgun_edge(h: &Harness, at: Vec3) -> Option<(Vec3, Vec3)> {
    let (_, p, f) = pgun_mesh(h)?;
    let mut best: Option<(f32, Vec3, Vec3)> = None;
    for q in &f {
        for i in 0..q.len() {
            let (a, b) = (p[q[i] as usize], p[q[(i + 1) % q.len()] as usize]);
            let d = ((a + b) * 0.5 - at).length();
            if best.map(|x| d < x.0).unwrap_or(true) {
                best = Some((d, a, b));
            }
        }
    }
    best.map(|x| (x.1, x.2))
}

fn pgun_vertex(h: &Harness, at: Vec3) -> Option<Vec3> {
    let (_, p, _) = pgun_mesh(h)?;
    p.iter().copied().min_by(|a, b| (*a - at).length().total_cmp(&(*b - at).length()))
}

fn pgun_cam(h: &mut Harness, target: Vec3, yaw: f32, pitch: f32, dist: f32) {
    h.st.camera.target = target;
    h.st.camera.yaw = yaw;
    h.st.camera.pitch = pitch;
    h.st.camera.dist = dist;
    h.steps(3);
}

fn pgun(h: &mut Harness) {
    use egui::Key;
    let upto: usize = std::env::var("FORME_PGUN_UPTO").ok().and_then(|s| s.parse().ok()).unwrap_or(usize::MAX);
    let mut log = PLog { lines: vec![], n: 0, undo: 0, problems: 0 };
    h.reset(Doc::default(), "Poly gun");
    h.key(Key::F3);
    h.steps(2);
    pgun_cam(h, Vec3::new(0.0, 10.0, 0.0), 0.45, 0.32, 200.0);
    log.undo = h.st.undo_labels().len();
    macro_rules! stop {
        () => {
            if log.n >= upto {
                return pgun_end(h, log);
            }
        };
    }
    // 1. a cube, 20 mm, on the view's target
    h.key(Key::B);
    h.steps(2);
    pgun_cam(h, Vec3::new(20.0, 5.0, 0.0), 0.45, 0.32, 200.0);
    log.note(h, "B: a Poly cube", "cube", true, false);
    stop!();
    // 2. the receiver: its +X face moved 40 along X (Face mode, W)
    h.key(Key::Num3);
    h.key(Key::W);
    let c = pgun_face(h, Vec3::new(10.0, 10.0, 0.0), Vec3::X).unwrap();
    h.click(h.screen_of(c));
    let ok = pgun_move(h, 0, 40.0);
    log.note(h, &format!("Face mode, the +X face picked, its X arrow dragged 40 mm{}", if ok { "" } else { " (ARROW NOT FOUND)" }), "front-out", true, false);
    stop!();
    // 3. thinner: the +Z face moved in by 4, the -Z face by 4
    let c = pgun_face(h, Vec3::new(30.0, 10.0, 10.0), Vec3::Z).unwrap();
    h.click(h.screen_of(c));
    pgun_move(h, 2, -4.0);
    log.note(h, "the +Z face moved -4 along Z", "side-in", true, false);
    stop!();
    pgun_cam(h, Vec3::new(20.0, 5.0, 0.0), 0.45 + std::f32::consts::PI, 0.32, 200.0);
    let c = pgun_face(h, Vec3::new(30.0, 10.0, -10.0), -Vec3::Z).unwrap();
    h.click(h.screen_of(c));
    pgun_move(h, 2, 4.0);
    log.note(h, "seen from the back, the -Z face moved +4", "back-in", true, false);
    stop!();
    // 4. loops across the length: the Cut tool, Ctrl + click on the top
    // front edge at x = -1, 13 and 28
    pgun_cam(h, Vec3::new(20.0, 5.0, 0.0), 0.45, 0.32, 200.0);
    h.key(Key::K);
    h.hold(Modifiers::CTRL);
    for x in [-1.0, 13.0, 28.0] {
        let p = h.screen_of(Vec3::new(x, 20.0, 6.0));
        h.move_to(p);
        h.steps(2);
        h.click(p);
    }
    h.hold(Modifiers::NONE);
    h.key(Key::Enter);
    log.note(h, "K, Ctrl + click on the top front edge at x -1, 13, 28: three loops", "loops", true, false);
    stop!();
    // 5. Ctrl + R on the front vertical edge, the pointer low on it
    h.hold(Modifiers::CTRL);
    h.key(Key::R);
    h.hold(Modifiers::NONE);
    let p = h.screen_of(Vec3::new(50.0, 5.0, 6.0));
    h.move_to(p);
    h.steps(2);
    h.click(p);
    let ys: Vec<String> = pgun_mesh(h).map(|(_, p, _)| p.iter().filter(|v| (v.x - 50.0).abs() < 0.01 && (v.z - 6.0).abs() < 0.01).map(|v| format!("{:.1}", v.y)).collect()).unwrap_or_default();
    log.note(h, &format!("Ctrl + R, a click on the front's vertical edge at y = 5: points on that edge now at y {}", ys.join(", ")), "loop-r", true, false);
    stop!();
    // 6. the grip: seen from below, the bottom face between x -1 and 13
    // extruded down 36 (Ctrl + E, the pointer down, a click)
    pgun_cam(h, Vec3::new(10.0, -10.0, 0.0), 0.55, -0.35, 220.0);
    h.key(Key::Num3);
    let c = pgun_face(h, Vec3::new(6.0, 0.0, 0.0), -Vec3::Y).unwrap();
    h.click(h.screen_of(c));
    let a = h.screen_of(c);
    let b = h.screen_of(c - Vec3::Y * 36.0);
    h.move_to(a);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    for i in 1..=12 {
        h.move_to(a + (b - a) * (i as f32 / 12.0));
    }
    h.click(b);
    let low = pgun_mesh(h).map(|(_, p, _)| p.iter().map(|v| v.y).fold(f32::MAX, f32::min)).unwrap_or(0.0);
    log.note(h, &format!("from below, the bottom face at x -1..13 extruded down by Ctrl + E: lowest point y {low:.2}"), "grip", true, false);
    stop!();
    // 7. its bottom face moved back 10 along X (a slanted grip)
    let c = pgun_face(h, Vec3::new(6.0, low, 0.0), -Vec3::Y).unwrap();
    h.click(h.screen_of(c));
    pgun_move(h, 0, -10.0);
    log.note(h, "the grip's bottom face moved -10 along X", "grip-slant", true, false);
    stop!();
    // 8. a loop round the grip: Ctrl + R on its front edge
    let (e0, e1) = pgun_edge(h, Vec3::new(8.0, -18.0, 6.0)).unwrap();
    h.hold(Modifiers::CTRL);
    h.key(Key::R);
    h.hold(Modifiers::NONE);
    let p = h.screen_of((e0 + e1) * 0.5);
    h.move_to(p);
    h.steps(2);
    h.click(p);
    log.note(h, "Ctrl + R on the grip's front edge: a loop round the grip", "grip-loop", true, false);
    stop!();
    // 9. the trigger: the bottom face at x 13..28 inset (I, the pointer in)
    // then extruded down 9
    h.key(Key::Num3);
    let c = pgun_face(h, Vec3::new(20.5, 0.0, 0.0), -Vec3::Y).unwrap();
    h.click(h.screen_of(c));
    let cs = h.screen_of(c);
    h.move_to(cs + vec2(110.0, 0.0));
    h.key(Key::I);
    for i in 1..=8 {
        h.move_to(cs + vec2(110.0 - 50.0 * i as f32 / 8.0, 0.0));
    }
    h.click(cs + vec2(60.0, 0.0));
    log.note(h, "the bottom face at x 13..28 inset by I", "trigger-inset", true, false);
    stop!();
    let a = h.screen_of(c);
    let b = h.screen_of(c - Vec3::Y * 9.0);
    h.move_to(a);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    for i in 1..=8 {
        h.move_to(a + (b - a) * (i as f32 / 8.0));
    }
    h.click(b);
    log.note(h, "the inset face extruded down 9: the trigger", "trigger", true, false);
    stop!();
    // 10. the barrel: the upper front face inset then pulled 30 along X
    pgun_cam(h, Vec3::new(40.0, 10.0, 0.0), 0.9, 0.25, 200.0);
    let c = pgun_face(h, Vec3::new(50.0, 15.0, 0.0), Vec3::X).unwrap();
    h.click(h.screen_of(c));
    let cs = h.screen_of(c);
    h.move_to(cs + vec2(90.0, 0.0));
    h.key(Key::I);
    for i in 1..=8 {
        h.move_to(cs + vec2(90.0 - 30.0 * i as f32 / 8.0, 0.0));
    }
    h.click(cs + vec2(60.0, 0.0));
    let a = h.screen_of(c);
    let b = h.screen_of(c + Vec3::X * 30.0);
    h.move_to(a);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    for i in 1..=12 {
        h.move_to(a + (b - a) * (i as f32 / 12.0));
    }
    h.click(b);
    let front = pgun_mesh(h).map(|(_, p, _)| p.iter().map(|v| v.x).fold(f32::MIN, f32::max)).unwrap_or(0.0);
    log.note(h, &format!("the upper front face inset (I) then extruded along X (Ctrl + E): front at x {front:.2}"), "barrel", true, false);
    stop!();
    // 11. the bore: the barrel's tip inset then pushed in 20
    let c = pgun_face(h, Vec3::new(front, 15.0, 0.0), Vec3::X).unwrap();
    h.click(h.screen_of(c));
    let cs = h.screen_of(c);
    h.move_to(cs + vec2(70.0, 0.0));
    h.key(Key::I);
    for i in 1..=8 {
        h.move_to(cs + vec2(70.0 - 30.0 * i as f32 / 8.0, 0.0));
    }
    h.click(cs + vec2(40.0, 0.0));
    let a = h.screen_of(c);
    let b = h.screen_of(c - Vec3::X * 20.0);
    h.move_to(a);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    for i in 1..=12 {
        h.move_to(a + (b - a) * (i as f32 / 12.0));
    }
    h.click(b);
    log.note(h, "the barrel's tip inset then pushed in 20 (the bore)", "bore", true, false);
    stop!();
    // 12. the rail: the top face at x 28..50 inset, pulled up 3
    pgun_cam(h, Vec3::new(30.0, 10.0, 0.0), 0.45, 0.55, 200.0);
    let c = pgun_face(h, Vec3::new(39.0, 20.0, 0.0), Vec3::Y).unwrap();
    h.click(h.screen_of(c));
    let cs = h.screen_of(c);
    h.move_to(cs + vec2(120.0, 0.0));
    h.key(Key::I);
    for i in 1..=8 {
        h.move_to(cs + vec2(120.0 - 40.0 * i as f32 / 8.0, 0.0));
    }
    h.click(cs + vec2(80.0, 0.0));
    let a = h.screen_of(c);
    let b = h.screen_of(c + Vec3::Y * 3.0);
    h.move_to(a);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    for i in 1..=8 {
        h.move_to(a + (b - a) * (i as f32 / 8.0));
    }
    h.click(b);
    log.note(h, "the top face at x 28..50 inset and pulled up 3 (the rail)", "rail", true, false);
    stop!();
    // 13. a slot panel on the flank: the Cut tool across the +Z face at
    // x 28..50, from the top-loop edge to the bottom one, twice
    pgun_cam(h, Vec3::new(30.0, 10.0, 0.0), 0.2, 0.15, 170.0);
    h.key(Key::K);
    for y in [20.0f32, 5.0] {
        let p = h.screen_of(Vec3::new(33.0, y, 6.0));
        h.move_to(p);
        h.steps(2);
        h.click(p);
    }
    h.key(Key::Enter);
    log.note(h, "K: two clicks on the flank's top edge and the loop at y 5, at x 33, Enter: a cut across the face", "cut", true, false);
    stop!();
    // 14. the receiver's back top edge bevelled: Edge mode, click, Ctrl + B,
    // the pointer to the right, 3 segments, a click
    pgun_cam(h, Vec3::new(10.0, 10.0, 0.0), -0.6, 0.35, 200.0);
    h.key(Key::Q);
    h.key(Key::Num2);
    let (e0, e1) = pgun_edge(h, Vec3::new(-10.0, 20.0, 0.0)).unwrap();
    let p = h.screen_of((e0 + e1) * 0.5);
    h.click(p);
    h.move_to(p);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    for i in 1..=10 {
        h.move_to(p + vec2(6.0 * i as f32, 0.0));
    }
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    h.steps(2);
    h.click(p + vec2(60.0, 0.0));
    log.note(h, "Edge mode, the back top edge picked, Ctrl + B, the pointer 60 points right, ] twice, a click", "bevel-back", true, false);
    stop!();
    // 15. the receiver's two top long edges and the back's bevelled run: the
    // top front edge and the top rear edge picked with Shift, Ctrl + B
    pgun_cam(h, Vec3::new(20.0, 10.0, 0.0), 0.45, 0.45, 200.0);
    h.key(Key::Num2);
    let (e0, e1) = pgun_edge(h, Vec3::new(5.0, 20.0, 6.0)).unwrap();
    let p0 = h.screen_of((e0 + e1) * 0.5);
    h.click(p0);
    let (e0, e1) = pgun_edge(h, Vec3::new(20.0, 20.0, 6.0)).unwrap();
    h.hold(Modifiers::SHIFT);
    h.click(h.screen_of((e0 + e1) * 0.5));
    h.hold(Modifiers::NONE);
    h.move_to(p0);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    for i in 1..=8 {
        h.move_to(p0 + vec2(5.0 * i as f32, 0.0));
    }
    h.click(p0 + vec2(40.0, 0.0));
    log.note(h, "two pieces of the top front edge (x -1..13, 13..28) picked with Shift, Ctrl + B: their bevel meets the back's", "bevel-top", true, false);
    stop!();
    // 16. the muzzle: the barrel's ring face (Face mode) chamfered
    pgun_cam(h, Vec3::new(60.0, 12.0, 0.0), 1.0, 0.2, 150.0);
    h.key(Key::Num3);
    let c = pgun_face(h, Vec3::new(front, 18.0, 0.0), Vec3::X).unwrap();
    let cp = h.screen_of(c);
    h.click(cp);
    h.move_to(cp);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    h.key(Key::C);
    for i in 1..=6 {
        h.move_to(cp + vec2(4.0 * i as f32, 0.0));
    }
    h.click(cp + vec2(24.0, 0.0));
    log.note(h, "Face mode, a muzzle face picked, Ctrl + B, C (rounded), the pointer right, a click", "muzzle", true, false);
    pgun_cam(h, Vec3::new(front, 15.0, 0.0), 1.1, 0.35, 45.0);
    h.shot(&format!("pgun/{:02}b-muzzle-close", log.n));
    stop!();
    // 17. a vertex: the grip's back bottom corner pulled back 4
    pgun_cam(h, Vec3::new(5.0, -15.0, 0.0), 0.45, -0.1, 200.0);
    h.key(Key::Num1);
    let v = pgun_vertex(h, Vec3::new(-11.0, -36.0, 6.0)).unwrap();
    h.click(h.screen_of(v));
    h.key(Key::W);
    pgun_move(h, 0, -4.0);
    log.note(h, &format!("Vertex mode, W, the grip's back bottom corner ({:.1}, {:.1}, {:.1}) pulled -4 along X", v.x, v.y, v.z), "vertex", true, false);
    stop!();
    // two faces apart inset together then pushed in (vents)
    pgun_cam(h, Vec3::new(10.0, 3.0, 0.0), 0.3, 0.15, 160.0);
    h.key(Key::Num3);
    let c1 = pgun_face(h, Vec3::new(-5.5, 2.5, 6.0), Vec3::Z).unwrap();
    let c2 = pgun_face(h, Vec3::new(20.5, 2.5, 6.0), Vec3::Z).unwrap();
    h.click(h.screen_of(c1));
    h.hold(Modifiers::SHIFT);
    h.click(h.screen_of(c2));
    h.hold(Modifiers::NONE);
    let cs = h.screen_of(c2);
    h.move_to(cs + vec2(80.0, 0.0));
    h.key(Key::I);
    for i in 1..=8 {
        h.move_to(cs + vec2(80.0 - 40.0 * i as f32 / 8.0, 0.0));
    }
    h.click(cs + vec2(40.0, 0.0));
    let a = h.screen_of(c2);
    let b = h.screen_of(c2 - Vec3::Z * 1.5);
    h.move_to(a);
    h.hold(Modifiers::CTRL);
    h.key(Key::E);
    h.hold(Modifiers::NONE);
    let b = a + (b - a).normalized() * 40.0;
    for i in 1..=8 {
        h.move_to(a + (b - a) * (i as f32 / 8.0));
    }
    h.click(b);
    log.note(h, "two flank faces apart picked (click, Shift + click), I, then Ctrl + E inwards: two vents", "vents", true, false);
    stop!();
    // the grip's front vertical edges rounded: Edge mode, both picked,
    // Ctrl + B, C (rounded), ] twice (3 segments), a click
    pgun_cam(h, Vec3::new(5.0, -18.0, 0.0), 0.9, 0.1, 170.0);
    h.key(Key::Num2);
    let mut first = true;
    for z in [6.0f32, -6.0] {
        if let Some((e0, e1)) = pgun_edge(h, Vec3::new(10.0, -27.0, z)) {
            let p = h.screen_of((e0 + e1) * 0.5);
            if !first {
                h.hold(Modifiers::SHIFT);
            }
            h.click(p);
            h.hold(Modifiers::NONE);
            first = false;
        }
    }
    let p0 = h.screen_of(Vec3::new(8.0, -27.0, 6.0));
    h.move_to(p0);
    h.hold(Modifiers::CTRL);
    h.key(Key::B);
    h.hold(Modifiers::NONE);
    if h.st.poly_bevel.as_ref().map(|b| b.chamfer).unwrap_or(false) {
        h.key(Key::C);
    }
    h.key(Key::CloseBracket);
    h.key(Key::CloseBracket);
    for i in 1..=8 {
        h.move_to(p0 + vec2(4.0 * i as f32, 0.0));
    }
    h.click(p0 + vec2(32.0, 0.0));
    let picked = h.st.poly_bevel.as_ref().map(|b| format!("{} edges, {} mm, {} segments, {}", b.edges.len(), crate_fmt(b.made), b.segments, if b.chamfer { "chamfer" } else { "rounded" })).unwrap_or_default();
    log.note(h, &format!("Edge mode, the grip's two lower front edges picked, Ctrl + B, rounded, 3 segments, a click ({picked})"), "grip-round", true, false);
    stop!();
    // a loop round the grip through its rounded edges
    let (e0, e1) = pgun_edge(h, Vec3::new(-9.0, -27.0, 6.0)).unwrap();
    h.hold(Modifiers::CTRL);
    h.key(Key::R);
    h.hold(Modifiers::NONE);
    let p = h.screen_of(e0.lerp(e1, 0.3));
    h.move_to(p);
    h.steps(2);
    h.shot(&format!("pgun/{:02}b-loop-preview", log.n));
    h.click(p);
    log.note(h, "Ctrl + R on the grip's lower back edge: a loop round the grip through the rounded rows", "grip-loop2", true, false);
    stop!();
    // 18. a face deleted (the ejection port) then undone
    pgun_cam(h, Vec3::new(20.0, 10.0, 0.0), 0.3, 0.3, 200.0);
    h.key(Key::Num3);
    let c = pgun_face(h, Vec3::new(20.5, 15.0, 6.0), Vec3::Z).unwrap();
    h.click(h.screen_of(c));
    h.key(Key::Delete);
    log.note(h, "a flank face picked, Delete", "deleted", true, true);
    stop!();
    h.hold(Modifiers::CTRL);
    h.key(Key::Z);
    h.hold(Modifiers::NONE);
    log.undo = h.st.undo_labels().len();
    log.note(h, "Ctrl + Z: the face back", "undone", false, false);
    stop!();
    // 19. the smooth preview (Alt + S), Object mode
    h.key(Key::Num4);
    h.hold(Modifiers::ALT);
    h.key(Key::S);
    h.hold(Modifiers::NONE);
    log.note(h, "Object mode, Alt + S: the smooth preview", "smooth", false, false);
    stop!();
    h.hold(Modifiers::ALT);
    h.key(Key::S);
    h.hold(Modifiers::NONE);
    // the rail's SUBDIVIDE card (Catmull-Clark once), then undone
    h.click(pos2(1507.0, 504.0));
    log.note(h, "the rail's SUBDIVIDE card", "subdivided", true, false);
    stop!();
    h.hold(Modifiers::CTRL);
    h.key(Key::Z);
    h.hold(Modifiers::NONE);
    log.undo = h.st.undo_labels().len();
    // 20. the whole thing from three sides
    h.st.selection.clear();
    h.st.poly_sel = None;
    pgun_cam(h, Vec3::new(25.0, -5.0, 0.0), 0.45, 0.3, 230.0);
    log.note(h, "Q, nothing picked: the gun", "final-front", false, false);
    pgun_cam(h, Vec3::new(25.0, -5.0, 0.0), 0.45 + std::f32::consts::PI, 0.3, 230.0);
    log.note(h, "seen from the other side", "final-back", false, false);
    pgun_cam(h, Vec3::new(25.0, -5.0, 0.0), 0.8, -0.45, 230.0);
    log.note(h, "seen from below", "final-below", false, false);
    pgun_end(h, log);
}

fn crate_fmt(x: f32) -> String {
    format!("{x:.2}")
}

fn pgun_end(h: &mut Harness, log: PLog) {
    let text = format!("{}\n{} gestures, {} with a problem\nundo: {:?}\n", log.lines.join("\n"), log.n, log.problems, h.st.undo_labels());
    std::fs::write(format!("{}/pgun.txt", h.out), &text).ok();
    eprintln!("PGUN {} gestures, {} with a problem", log.n, log.problems);
    if let Ok(path) = std::env::var("FORME_SAVE") {
        std::fs::write(&path, serde_json::to_string(&h.st.doc).unwrap_or_default()).ok();
    }
}

/// Forme Poly in the main app's Poly tab (5 Dec. 2026): its objects are the
/// document's. An old Poly mesh converted, a cube cut live by a cylinder
/// and bevelled, Ctrl + Z / Y through the document, the Forme tab drawing
/// them (the tool hidden), the tool moved there, saved and read again.
fn fpoly_tab(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::fpoly::host;
    use nurbs_app::fpoly::state::{Mode, Prim};
    h.reset(test_part(), "Poly objects");
    // a Poly mesh of the tab before, beside the part
    h.st.add_poly(nurbs_app::poly::PolyShape::Cube);
    let old = *h.st.selection.last().unwrap();
    h.st.edit("place", |d| d.feature_mut(old).unwrap().origin = DVec3::new(-50.0, 0.0, 0.0));
    h.st.camera.target = Vec3::new(10.0, 8.0, 0.0);
    h.st.camera.dist = 200.0;
    h.st.camera.yaw = 0.55;
    h.st.camera.pitch = 0.42;
    // the navigation sphere on (a common element: in every tab)
    h.st.settings.nav = true;
    h.key(Key::F3);
    h.steps(3);
    let converted = h.st.doc.feature(old).map(host::is_ngon).unwrap_or(false);
    eprintln!("fpoly: the old Poly cube converted: {converted}");
    h.shot("fpoly/01-poly-tab");
    // the common frame's mode keys (1 Object, 2 Vertex, 3 Edge, 4 Face)
    for (k, want) in [(Key::Num2, Mode::Vertex), (Key::Num3, Mode::Edge), (Key::Num4, Mode::Face), (Key::Num1, Mode::Object)] {
        h.key(k);
        h.steps(1);
        let m = h.st.fpoly.as_ref().unwrap().mode;
        eprintln!("fpoly: key {k:?} → {m:?} (app {:?}){}", h.st.sel_mode, if m == want { "" } else { "  !! wrong" });
    }
    // a cube and a cylinder through it, Sub, live
    let p = h.st.fpoly.as_mut().unwrap();
    p.create_at_origin(Prim::Cube);
    let cube = p.sel_objs[0];
    p.checkpoint("Move");
    p.scene.get_mut(cube).unwrap().base.translate(glam::DVec3::new(50.0, 0.0, 0.0));
    p.changed();
    p.create_at_origin(Prim::Cylinder);
    let cyl = p.sel_objs[0];
    p.checkpoint("Move");
    p.scene.get_mut(cyl).unwrap().base.translate(glam::DVec3::new(50.0, -5.0, 0.0));
    p.changed();
    p.refresh();
    h.steps(2);
    let p = h.st.fpoly.as_mut().unwrap();
    p.sel_objs = vec![cube, cyl];
    p.active = Some(cube);
    p.boolean(forme_poly::Op::Sub);
    h.steps(2);
    h.shot("fpoly/02-sub");
    // its hard edges bevelled
    let p = h.st.fpoly.as_mut().unwrap();
    p.sel_objs = vec![cube];
    p.active = Some(cube);
    p.set_mode(Mode::Edge);
    p.select_hard(false);
    h.steps(1);
    h.key(Key::B);
    h.key(Key::Enter);
    h.steps(2);
    let bevels = |h: &Harness| h.st.doc.feature(cube).and_then(|f| f.mesh.as_ref()).and_then(|m| m.ngon.as_ref()).map(|n| n.bevels.len()).unwrap_or(0);
    eprintln!("fpoly: undo list {:?}", h.st.undo_labels());
    eprintln!("fpoly: bevels on the cube {}", bevels(h));
    h.shot("fpoly/03-bevel");
    h.hold(Modifiers::CTRL);
    h.key(Key::Z);
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("fpoly: after Ctrl + Z, bevels {} · edges picked {}", bevels(h), h.st.fpoly.as_ref().unwrap().sel_edges.len());
    h.shot("fpoly/04-undo");
    h.hold(Modifiers::CTRL);
    h.key(Key::Y);
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("fpoly: after Ctrl + Y, bevels {}", bevels(h));
    // the old cube moved by its gizmo's X arrow, at the pointer (W, Object mode)
    h.key(Key::Num1);
    let p = h.st.fpoly.as_mut().unwrap();
    p.sel_objs = vec![old];
    p.active = Some(old);
    h.key(Key::W);
    h.steps(2);
    let x0 = host::read(&h.st.doc).get(old).map(|o| o.base.pos[0].x).unwrap_or(0.0);
    let (c, ends) = h.st.fpoly.as_ref().unwrap().gizmo_axes().unwrap();
    let a = c + (ends[0] - c) * 0.8;
    let n_undo = h.st.undo_labels().len();
    h.drag(pos2(a.x, a.y), pos2(a.x + (ends[0] - c).normalize().x * 60.0, a.y + (ends[0] - c).normalize().y * 60.0), 12, true);
    h.steps(2);
    let x1 = host::read(&h.st.doc).get(old).map(|o| o.base.pos[0].x).unwrap_or(0.0);
    eprintln!("fpoly: the old cube dragged on its X arrow: {:.2} mm in the document, {} undo step(s) ({:?})", x1 - x0, h.st.undo_labels().len() - n_undo, h.st.undo_labels().last());
    h.shot("fpoly/04b-moved");
    // a bevel face picked: its pop-up
    h.key(Key::Num4);
    let p = h.st.fpoly.as_mut().unwrap();
    p.active = Some(cube);
    let m = p.mesh_of(cube).unwrap().clone();
    let e = p.evals.get(&cube).unwrap();
    let bf = (0..m.faces.len()).find(|&f| e.bevel_of.contains_key(&m.faces[f].id) && m.face_normal(f).y > 0.3 && m.face_normal(f).z > 0.3);
    if let Some(f) = bf {
        let at = m.face_centre(f).as_vec3();
        let q = h.st.fpoly.as_ref().unwrap().view().project(at).unwrap();
        h.click(pos2(q[0], q[1]));
        h.steps(2);
        eprintln!("fpoly: a bevel face clicked: pop-up {:?}", nurbs_app::fpoly::ui::popup_subject(h.st.fpoly.as_ref().unwrap()).map(|x| x.1));
        h.shot("fpoly/04c-popup");
    }
    // every element tagged Common or Poly (Settings › Display)
    h.st.settings.show_scopes = true;
    h.steps(2);
    h.shot("fpoly/04d-scopes");
    h.st.settings.show_scopes = false;
    // the Forme tab: the objects drawn with the part, the tool hidden
    h.key(Key::F1);
    h.settle();
    h.shot("fpoly/05-forme-tab");
    h.st.settings.show_scopes = true;
    h.steps(2);
    h.shot("fpoly/05b-forme-scopes");
    h.st.settings.show_scopes = false;
    // the tool moved there: the result made again
    let n0 = h.st.doc.feature(cube).and_then(|f| f.mesh.as_ref()).map(|m| m.verts.len()).unwrap_or(0);
    h.st.edit("Move", |d| d.feature_mut(cyl).unwrap().origin.z += 6.0);
    h.steps(3);
    let n1 = h.st.doc.feature(cube).and_then(|f| f.mesh.as_ref()).map(|m| m.verts.len()).unwrap_or(0);
    let c0 = h.st.doc.feature(cube).and_then(|f| f.mesh.as_ref()).map(|m| m.ptr());
    eprintln!("fpoly: tool moved in the Forme tab: the cube's result {n0} → {n1} points ({c0:?})");
    h.shot("fpoly/06-tool-moved");
    // saved and read again: the same scene
    let text = serde_json::to_string(&h.st.doc).unwrap();
    let back: Doc = serde_json::from_str(&text).unwrap();
    let (a, b) = (host::read(&h.st.doc), host::read(&back));
    let same = a.objects.len() == b.objects.len() && a.objects.iter().zip(&b.objects).all(|(x, y)| x.base.pos.len() == y.base.pos.len() && x.base.pos.iter().zip(&y.base.pos).all(|(p, q)| (*p - *q).length() < 1e-9) && x.bools == y.bools && x.bevels.len() == y.bevels.len());
    eprintln!("fpoly: saved ({} kB) and read again: same scene {same}", text.len() / 1024);
    h.key(Key::F3);
    h.steps(3);
    h.shot("fpoly/07-back-in-poly");
}


// ---- ptools: the Poly tab's Maya tools, by keys and pointer -------------

/// Romain, 5 Dec.: "assure toi que les outils de modélisation polygonale
/// fonctionnent bien… proche de Maya: Knife (S), Connect (Shift + C), Bevel,
/// Extrude (Ctrl + E), Quick Edge extrude, Merge (Shift + M), Bridge
/// (Shift + B), Fill Hole (Shift + A)". Each tool on a cube of its own,
/// driven by keys and pointer events in the Poly tab; after each gesture a
/// line in ptools.txt with the mesh's topology checked (open, bad,
/// degenerate, bent faces), the undo step and the readout, and a shot.
struct PtLog {
    lines: Vec<String>,
    bad: usize,
    /// The shots' folder ("ptools", "pmaya").
    dir: &'static str,
}

fn pt_obj(h: &Harness, obj: u32) -> forme_poly::Mesh {
    h.st.fpoly.as_ref().unwrap().mesh_of(obj).cloned().unwrap_or_default()
}

fn pt_screen(h: &Harness, p: DVec3) -> Pos2 {
    let q = h.st.fpoly.as_ref().unwrap().view().project(p.as_vec3()).unwrap_or([0.0, 0.0]);
    pos2(q[0], q[1])
}

impl PtLog {
    /// One line: what was done, the mesh's state, and whether it is as
    /// wanted (`closed`: Some(true) must be closed, Some(false) open).
    fn note(&mut self, h: &mut Harness, what: &str, obj: u32, closed: Option<bool>, shot: &str) {
        h.steps(2);
        let m = pt_obj(h, obj);
        let c = forme_poly::check(&m);
        let p = h.st.fpoly.as_ref().unwrap();
        let undo = h.st.undo_labels().last().cloned().unwrap_or_default();
        let toast = h.st.toast.as_ref().map(|t| format!("{}{}", if t.warn { "WARN " } else { "" }, t.text)).unwrap_or_default();
        let readout = p.shown_readout().unwrap_or_default().to_string();
        let mut flags = Vec::new();
        if c.bad > 0 {
            flags.push(format!("{} bad edges", c.bad));
        }
        if c.degenerate > 0 {
            flags.push(format!("{} degenerate", c.degenerate));
        }
        if c.zero > 0 {
            flags.push(format!("{} zero-length", c.zero));
        }
        if let Some(want) = closed {
            if want != c.closed() {
                flags.push(if want { format!("open ({} open edges)", c.open) } else { "closed".into() });
            }
        }
        if closed == Some(true) && m.volume() < 0.0 {
            flags.push("inside out".into());
        }
        let mark = if flags.is_empty() { "  " } else { "!!" };
        if !flags.is_empty() {
            self.bad += 1;
        }
        let line = format!("{mark} {what}: {c}; mode {:?}, picked {}f {}e {}v; undo «{undo}»; readout «{readout}»; toast «{toast}»{}", p.mode, p.sel_faces.len(), p.sel_edges.len(), p.sel_verts.len(), if flags.is_empty() { String::new() } else { format!(" · {}", flags.join(", ")) });
        eprintln!("{}: {line}", self.dir);
        self.lines.push(line);
        h.shot(&format!("{}/{shot}", self.dir));
        h.st.toast = None;
    }
}

/// A fresh cube at x (20 mm, standing on the ground), picked, the camera on it.
fn pt_cube(h: &mut Harness, x: f64) -> u32 {
    use nurbs_app::fpoly::state::Prim;
    h.key(egui::Key::Num1);
    let p = h.st.fpoly.as_mut().unwrap();
    p.create_at_origin(Prim::Cube);
    let id = p.sel_objs[0];
    p.checkpoint("Move");
    p.scene.get_mut(id).unwrap().base.translate(DVec3::new(x, 0.0, 0.0));
    p.changed();
    p.refresh();
    p.active = Some(id);
    let (lo, hi) = p.mesh_of(id).and_then(|m| m.bounds()).unwrap();
    let c = (lo + hi) * 0.5;
    pt_look(h, c.as_vec3(), 150.0, 0.6, 0.5);
    id
}

/// The app's camera (the editor takes it each frame).
fn pt_look(h: &mut Harness, target: Vec3, dist: f32, yaw: f32, pitch: f32) {
    h.st.camera.target = target;
    h.st.camera.dist = dist;
    h.st.camera.yaw = yaw;
    h.st.camera.pitch = pitch;
    h.steps(2);
}

/// The face of the mesh whose normal is nearest `n` (index).
fn pt_face(m: &forme_poly::Mesh, n: DVec3) -> usize {
    (0..m.faces.len()).max_by(|&a, &b| m.face_normal(a).dot(n).total_cmp(&m.face_normal(b).dot(n))).unwrap()
}

/// The edge whose middle is nearest `p`.
fn pt_edge(m: &forme_poly::Mesh, p: DVec3) -> (u32, u32) {
    m.edges().into_iter().min_by(|&(a, b), &(c, d)| {
        let ma = (m.pos[a as usize] + m.pos[b as usize]) * 0.5;
        let mb = (m.pos[c as usize] + m.pos[d as usize]) * 0.5;
        (ma - p).length().total_cmp(&(mb - p).length())
    }).unwrap()
}

/// A click on a face's middle (Shift: added).
fn pt_click_face(h: &mut Harness, obj: u32, f: usize, add: bool) -> bool {
    let m = pt_obj(h, obj);
    let id = m.faces[f].id;
    let q = pt_screen(h, m.face_centre(f));
    h.hold(if add { Modifiers::SHIFT } else { Modifiers::NONE });
    h.click(q);
    h.hold(Modifiers::NONE);
    let ok = h.st.fpoly.as_ref().unwrap().sel_faces.contains(&id);
    if !ok {
        eprintln!("ptools: !! the click on face {id} did not pick it");
    }
    ok
}

/// A click on an edge's middle (Shift: added).
fn pt_click_edge(h: &mut Harness, obj: u32, e: (u32, u32), add: bool) -> bool {
    let m = pt_obj(h, obj);
    let q = pt_screen(h, (m.pos[e.0 as usize] + m.pos[e.1 as usize]) * 0.5);
    h.hold(if add { Modifiers::SHIFT } else { Modifiers::NONE });
    h.click(q);
    h.hold(Modifiers::NONE);
    let k = forme_poly::mesh::ekey(e.0, e.1);
    let ok = h.st.fpoly.as_ref().unwrap().sel_edges.iter().any(|&(a, b)| forme_poly::mesh::ekey(a, b) == k);
    if !ok {
        eprintln!("ptools: !! the click on edge {e:?} did not pick it");
    }
    ok
}

/// A click on a point (Shift: added).
fn pt_click_vert(h: &mut Harness, obj: u32, v: u32, add: bool) -> bool {
    let m = pt_obj(h, obj);
    let q = pt_screen(h, m.pos[v as usize]);
    h.hold(if add { Modifiers::SHIFT } else { Modifiers::NONE });
    h.click(q);
    h.hold(Modifiers::NONE);
    let ok = h.st.fpoly.as_ref().unwrap().sel_verts.contains(&v);
    if !ok {
        eprintln!("ptools: !! the click on point {v} did not pick it");
    }
    ok
}

fn pt_keys(h: &mut Harness, m: Modifiers, k: egui::Key) {
    h.hold(m);
    h.key(k);
    h.hold(Modifiers::NONE);
    h.steps(1);
}

/// The middle button dragged across the view (the last operation's size;
/// Shift: its segments).
fn pt_mid(h: &mut Harness, dx: f32, shift: bool) {
    let a = pos2(700.0, 650.0);
    h.hold(if shift { Modifiers::SHIFT } else { Modifiers::NONE });
    h.mpress(a, true);
    for i in 1..=10 {
        h.move_to(a + egui::vec2(dx * i as f32 / 10.0, 0.0));
    }
    h.mpress(a + egui::vec2(dx, 0.0), false);
    h.hold(Modifiers::NONE);
    h.steps(1);
}

/// Shift + drag on the move gizmo's arrow `axis` by `px` points.
fn pt_gizmo_shift(h: &mut Harness, axis: usize, px: f32) {
    h.key(egui::Key::W);
    h.steps(2);
    let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() else {
        eprintln!("ptools: !! no gizmo");
        return;
    };
    eprintln!("ptools: gizmo at {c:?}, arrow {axis} to {:?}", ends[axis]);
    let d = (ends[axis] - c).normalize();
    let a = c + (ends[axis] - c) * 0.8;
    h.hold(Modifiers::SHIFT);
    h.drag(pos2(a.x, a.y), pos2(a.x + d.x * px, a.y + d.y * px), 12, true);
    h.hold(Modifiers::NONE);
    h.key(egui::Key::Q);
    h.steps(1);
}

/// A marking menu: the right button held at `at` (with `m`), the menu
/// shown, then let go towards slot `k` (N, NE, E… clockwise).
fn pm_mark(h: &mut Harness, at: Pos2, m: Modifiers, k: usize, shot: Option<&str>) {
    h.hold(m);
    h.rpress(at, true);
    h.steps(18);
    // k + 8: shown towards octant k, let go back in the middle (nothing run)
    let a = (k % 8) as f32 * std::f32::consts::FRAC_PI_4;
    let mut to = at + egui::vec2(a.sin(), -a.cos()) * 80.0;
    for i in 1..=6 {
        h.move_to(at + (to - at) * (i as f32 / 6.0));
    }
    if let Some(s) = shot {
        h.steps(2);
        h.shot(s);
    }
    if k >= 8 {
        to = at;
        h.move_to(to);
    }
    h.rpress(to, false);
    h.hold(Modifiers::NONE);
    h.steps(2);
}

/// Romain's list of 5 Dec., 18 h 37, in the Poly tab by keys and pointer:
/// the bevel of his img2, Knife loops through pentagons and triangles
/// (img1), the marking menus, the manipulator (an axis picked then the
/// middle button, W held for its orientation), V snap, the extrusion's
/// arrow, Bridge of faces and groups, Target Weld. Each gesture logged
/// with the mesh's check in `pmaya.txt`, shots `pmaya/NN-…`.
fn poly_maya(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Poly Maya");
    h.key(Key::F3);
    h.steps(3);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "pmaya" };
    let y = DVec3::Y;

    // 1. img2: a post on a cube (its top inset and pulled up), two of the
    // post's edges meeting at its corner bevelled
    let o = pt_cube(h, 0.0);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    h.key(Key::I);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 60.0, false);
    h.key(Key::Enter);
    log.note(h, "the top inset and pulled up (I, Ctrl + E, middle drag)", o, Some(true), "01-post");
    h.key_now(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let tops: Vec<u32> = (0..m.pos.len() as u32).filter(|&v| (m.pos[v as usize].y - hi.y).abs() < 1e-6).collect();
    let px = tops.iter().map(|&v| m.pos[v as usize].x).fold(f64::MIN, f64::max);
    let pz = tops.iter().map(|&v| m.pos[v as usize].z).fold(f64::MIN, f64::max);
    let nx = tops.iter().map(|&v| m.pos[v as usize].x).fold(f64::MAX, f64::min);
    let top_front = pt_edge(&m, DVec3::new((px + nx) * 0.5, hi.y, pz));
    let upright = pt_edge(&m, DVec3::new(nx, (hi.y + lo.y + 20.0) * 0.5, pz));
    pt_click_edge(h, o, top_front, false);
    pt_click_edge(h, o, upright, true);
    pt_keys(h, Modifiers::CTRL, Key::B);
    pt_mid(h, 50.0, false);
    log.note(h, "Ctrl + B on the post's top front edge and its front left upright (img2), middle drag", o, Some(true), "02-bevel-corner");
    h.key(Key::Enter);

    // 2. img1: a block chamfered along its right top edge, a Knife loop
    // from the top's front edge (round through the pentagons)
    let o = pt_cube(h, 60.0);
    h.key_now(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    pt_click_edge(h, o, pt_edge(&m, DVec3::new(hi.x, hi.y, c.z)), false);
    pt_keys(h, Modifiers::CTRL, Key::B);
    pt_mid(h, 40.0, false);
    h.key(Key::Enter);
    log.note(h, "the right top edge chamfered (Ctrl + B)", o, Some(true), "03-chamfer");
    let n0 = pt_obj(h, o).faces.len();
    h.key(Key::S);
    h.steps(1);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let at = pt_screen(h, DVec3::new(lo.x + (hi.x - lo.x) * 0.3, hi.y, hi.z - 1.0));
    h.hold(Modifiers::CTRL);
    h.move_to(at);
    h.steps(2);
    h.shot("pmaya/04a-loop-shown");
    h.click(at);
    h.hold(Modifiers::NONE);
    h.key(Key::Enter);
    log.note(h, &format!("S, Ctrl + click on the top's front edge: a loop round the chamfered block (faces {n0} → {})", pt_obj(h, o).faces.len()), o, Some(true), "04-loop-pentagons");

    // 3. the top cut by a diagonal (two triangles), the loop across it
    let o = pt_cube(h, 120.0);
    h.key_now(Key::Num1);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let corner = |x: f64, z: f64| (0..m.pos.len() as u32).min_by(|&a, &b| (m.pos[a as usize] - DVec3::new(x, hi.y, z)).length().total_cmp(&(m.pos[b as usize] - DVec3::new(x, hi.y, z)).length())).unwrap();
    pt_click_vert(h, o, corner(lo.x, lo.z), false);
    pt_click_vert(h, o, corner(hi.x, hi.z), true);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    log.note(h, "Shift + C on two opposite top corners: the top in two triangles", o, Some(true), "05-diagonal");
    let n0 = pt_obj(h, o).faces.len();
    h.key(Key::S);
    h.steps(1);
    let at = pt_screen(h, DVec3::new(lo.x + (hi.x - lo.x) * 0.3, hi.y - 1.0, hi.z));
    h.hold(Modifiers::CTRL);
    h.move_to(at);
    h.click(at);
    h.hold(Modifiers::NONE);
    h.key(Key::Enter);
    log.note(h, &format!("S, Ctrl + click on the front face by its top edge: the loop crosses the triangles (faces {n0} → {})", pt_obj(h, o).faces.len()), o, Some(true), "06-loop-triangles");

    // 4. the marking menus: the right button (components), Shift (tools),
    // Ctrl (conversions); Face picked from the menu
    let o = pt_cube(h, 180.0);
    h.key_now(Key::Num4);
    let m = pt_obj(h, o);
    let top = pt_face(&m, y);
    let at = pt_screen(h, m.face_centre(top));
    pm_mark(h, at, Modifiers::NONE, 4, Some("pmaya/07-menu-select"));
    log.note(h, "the right button held on the cube, let go down (Face)", o, Some(true), "08-menu-face");
    pt_click_face(h, o, top, false);
    pm_mark(h, at, Modifiers::SHIFT, 5 + 8, Some("pmaya/09-menu-tools"));
    pm_mark(h, at, Modifiers::CTRL, 0, Some("pmaya/10-menu-convert"));
    log.note(h, "Ctrl + right button, let go up (To Edges)", o, Some(true), "11-menu-to-edges");

    // 5. the manipulator: an arrow clicked stays picked (yellow), then the
    // middle button anywhere moves along it (Maya)
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let top = pt_face(&m, y);
    pt_click_face(h, o, top, false);
    h.key(Key::W);
    h.steps(2);
    if let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let a = c + (ends[1] - c) * 0.75;
        h.click(pos2(a.x, a.y));
        h.steps(2);
        h.shot("pmaya/12-axis-picked");
        let y0 = pt_obj(h, o).bounds().unwrap().1.y;
        let p = pos2(560.0, 520.0);
        h.mpress(p, true);
        for i in 1..=10 {
            h.move_to(p + egui::vec2(0.0, -6.0 * i as f32));
        }
        h.mpress(p + egui::vec2(0.0, -60.0), false);
        let y1 = pt_obj(h, o).bounds().unwrap().1.y;
        log.note(h, &format!("the Y arrow clicked, then the middle button dragged up off the gizmo: the top {:+.2} mm", y1 - y0), o, Some(true), "13-axis-mmb");
    }
    // W held and a click: the orientation's menu, let go right (Object)
    if let Some((c, _)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let at = pos2(c.x + 160.0, c.y + 40.0);
        h.key_hold(Key::W, true);
        h.steps(2);
        h.press(at, true);
        h.steps(18);
        let to = at + egui::vec2(80.0, 0.0);
        for i in 1..=6 {
            h.move_to(at + (to - at) * (i as f32 / 6.0));
        }
        h.steps(2);
        h.shot("pmaya/14-orient-menu");
        h.press(to, false);
        h.key_hold(Key::W, false);
        h.steps(2);
        let o2 = h.st.fpoly.as_ref().unwrap().orient;
        eprintln!("pmaya: orientation now {}", o2.name());
    }
    // R: the scale's side squares and centre cube; E: the rings
    h.key(Key::R);
    h.steps(2);
    h.shot("pmaya/15-scale");
    h.key(Key::E);
    h.steps(2);
    h.shot("pmaya/16-rotate");
    h.key(Key::W);

    // 6. V: a point dragged by its free handle snaps onto another point
    let o = pt_cube(h, 240.0);
    // set 4 mm beside the cube before (whose top went up 5.5 mm)
    let prev = h.st.fpoly.as_ref().unwrap().scene.objects.iter().rev().nth(1).map(|ob| ob.id).unwrap();
    let pm = pt_obj(h, prev);
    let (_, phi) = pm.bounds().unwrap();
    {
        let (lo, _) = pt_obj(h, o).bounds().unwrap();
        let p = h.st.fpoly.as_mut().unwrap();
        p.checkpoint("Move");
        p.scene.get_mut(o).unwrap().base.translate(DVec3::new(phi.x + 4.0 - lo.x, 0.0, 0.0));
        p.changed();
        p.refresh();
    }
    h.key_now(Key::Num1);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let corner = |x: f64, y: f64, z: f64| (0..m.pos.len() as u32).min_by(|&a, &b| (m.pos[a as usize] - DVec3::new(x, y, z)).length().total_cmp(&(m.pos[b as usize] - DVec3::new(x, y, z)).length())).unwrap();
    let v = corner(lo.x, hi.y, hi.z);
    // the target: the cube before's front right top corner, 4 mm off
    let tp = (0..pm.pos.len()).map(|i| pm.pos[i]).min_by(|a, b| (*a - phi).length().total_cmp(&(*b - phi).length())).unwrap();
    pt_look(h, ((tp + m.pos[v as usize]) * 0.5).as_vec3(), 110.0, 0.6, 0.5);
    pt_click_vert(h, o, v, false);
    h.key(Key::W);
    h.steps(2);
    if let Some((c, _)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let target = pt_screen(h, tp);
        h.key_hold(Key::V, true);
        h.steps(1);
        h.press(pos2(c.x, c.y), true);
        for i in 1..=12 {
            let q = pos2(c.x, c.y) + (target + egui::vec2(6.0, -5.0) - pos2(c.x, c.y)) * (i as f32 / 12.0);
            h.move_to(q);
        }
        h.steps(2);
        h.shot("pmaya/17-snap-v");
        h.press(target + egui::vec2(6.0, -5.0), false);
        h.key_hold(Key::V, false);
        let m2 = pt_obj(h, o);
        let gap = (m2.pos[v as usize] - tp).length();
        log.note(h, &format!("V held, the front left top corner dragged by the gizmo's centre near the cube before's front right top corner: {:.3} mm from it", gap), o, Some(true), "18-snap-v-done");
    }
    pt_keys(h, Modifiers::CTRL, Key::Z);

    // 7. Extrude: its arrow along the normal, dragged
    let o = pt_cube(h, 300.0);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let f = pt_face(&m, DVec3::X);
    pt_click_face(h, o, f, false);
    pt_keys(h, Modifiers::CTRL, Key::E);
    log.note(h, "Ctrl + E on the +X face: its arrow", o, Some(true), "19-extrude-arrow");
    if let Some((a, b)) = h.st.fpoly.as_ref().unwrap().extrude_arrow() {
        let (sa, sb) = (pt_screen(h, a), pt_screen(h, b));
        let g = sa + (sb - sa) * 0.8;
        let d = (sb - sa).normalized();
        h.drag(g, g + d * 70.0, 12, true);
        log.note(h, "its arrow dragged out 70 points", o, Some(true), "20-extrude-dragged");
    }

    // 8. Bridge: two faces looking up make a handle (6 rows by default),
    // then a group of two faces with another
    let o = pt_cube(h, 360.0);
    h.key_now(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    pt_click_edge(h, o, pt_edge(&m, DVec3::new(c.x, hi.y, hi.z)), false);
    pt_click_edge(h, o, pt_edge(&m, DVec3::new(c.x, hi.y, lo.z)), true);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    pt_mid(h, 24.0, true);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let ups: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.9).collect();
    let left = ups.iter().copied().min_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
    let right = ups.iter().copied().max_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
    pt_click_face(h, o, left, false);
    pt_click_face(h, o, right, true);
    pt_keys(h, Modifiers::SHIFT, Key::B);
    log.note(h, "Shift + B on the top's two outer strips (both look up): a handle", o, Some(true), "21-bridge-handle");
    pt_mid(h, -72.0, false);
    log.note(h, "middle drag left (fewer divisions)", o, Some(true), "22-bridge-fewer");
    pt_keys(h, Modifiers::CTRL, Key::Z);
    // two posts three storeys high (the outer strips pulled up three
    // times); on each, its inner walls of the top two storeys: two groups
    // of two faces looking at each other, bridged straight
    let o = pt_cube(h, 420.0);
    h.key_now(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    pt_click_edge(h, o, pt_edge(&m, DVec3::new(c.x, hi.y, hi.z)), false);
    pt_click_edge(h, o, pt_edge(&m, DVec3::new(c.x, hi.y, lo.z)), true);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    pt_mid(h, 24.0, true);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let ups: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.9).collect();
    let left = ups.iter().copied().min_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
    let right = ups.iter().copied().max_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
    pt_click_face(h, o, left, false);
    pt_click_face(h, o, right, true);
    for _ in 0..3 {
        pt_keys(h, Modifiers::CTRL, Key::E);
        pt_mid(h, 60.0, false);
    }
    {
        let m = pt_obj(h, o);
        let (lo, hi) = m.bounds().unwrap();
        pt_look(h, ((lo + hi) * 0.5).as_vec3(), 190.0, 0.45, 0.3);
    }
    log.note(h, "the two outer strips pulled up three times (Ctrl + E, middle drag)", o, Some(true), "23a-posts");
    let m = pt_obj(h, o);
    let walls: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).x.abs() > 0.9 && m.face_centre(f).y > hi.y + 0.1 && (m.face_centre(f).x - c.x).abs() < (hi.x - lo.x) * 0.3).collect();
    let mut ys: Vec<f64> = walls.iter().map(|&f| m.face_centre(f).y).collect();
    ys.sort_by(f64::total_cmp);
    ys.dedup_by(|a, b| (*a - *b).abs() < 0.1);
    let upper: Vec<usize> = walls.into_iter().filter(|&f| ys.len() >= 2 && m.face_centre(f).y > ys[ys.len() - 2] - 0.1).collect();
    eprintln!("pmaya: {} upper inner walls", upper.len());
    let mut all = true;
    for (i, &f) in upper.iter().enumerate() {
        all &= pt_click_face(h, o, f, i > 0);
    }
    if !all {
        let ids: Vec<u32> = upper.iter().map(|&f| m.faces[f].id).collect();
        h.st.fpoly.as_mut().unwrap().sel_faces = ids;
        eprintln!("pmaya: the far walls picked by code (the near post hides them)");
    }
    pt_keys(h, Modifiers::SHIFT, Key::B);
    log.note(h, &format!("Shift + B on two groups (each post's top two inner walls, {} faces picked)", upper.len()), o, Some(true), "23-bridge-groups");

    // 9. Target Weld (Shift + right button, let go down): a corner dragged
    // onto its neighbour
    let o = pt_cube(h, 480.0);
    h.key_now(Key::Num1);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let corner = |x: f64, y: f64, z: f64| (0..m.pos.len() as u32).min_by(|&a, &b| (m.pos[a as usize] - DVec3::new(x, y, z)).length().total_cmp(&(m.pos[b as usize] - DVec3::new(x, y, z)).length())).unwrap();
    let a = corner(hi.x, hi.y, hi.z);
    let b = corner(lo.x, hi.y, hi.z);
    let at = pt_screen(h, (lo + hi) * 0.5);
    pm_mark(h, at, Modifiers::SHIFT, 4, Some("pmaya/24-menu-weld"));
    let (sa, sb) = (pt_screen(h, m.pos[a as usize]), pt_screen(h, m.pos[b as usize]));
    h.press(sa, true);
    for i in 1..=10 {
        h.move_to(sa + (sb - sa) * (i as f32 / 10.0));
    }
    h.steps(2);
    h.shot("pmaya/25-weld-drag");
    h.press(sb, false);
    log.note(h, "Target Weld: the front right top corner dragged onto the front left one", o, Some(true), "26-weld");
    h.key(Key::Q);

    pt_look(h, Vec3::new(240.0, 15.0, 0.0), 600.0, 0.35, 0.45);
    h.key_now(Key::Num4);
    h.steps(3);
    h.shot("pmaya/27-all");
    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/pmaya.txt", h.out), text);
    eprintln!("pmaya: {} problem line(s)", log.bad);
}

/// The object's history as one line: each step, "off", "(left out)" past
/// the marker, "FAILED" when the evaluation left it out.
fn ph_steps(h: &Harness, obj: u32) -> String {
    let p = h.st.fpoly.as_ref().unwrap();
    let Some(o) = p.scene.get(obj) else { return String::new() };
    let failed: Vec<_> = p.evals.get(&obj).map(|e| e.failed.iter().map(|(s, _)| *s).collect()).unwrap_or_default();
    let steps = o.steps();
    let marker = o.marker.unwrap_or(steps.len());
    steps.iter().enumerate().map(|(i, &s)| {
        let mut t = o.step_name(s);
        if !o.step_on(s) {
            t += " off";
        }
        if i >= marker {
            t += " (left out)";
        }
        if failed.contains(&s) {
            t += " FAILED";
        }
        t
    }).collect::<Vec<_>>().join(" · ")
}

/// The highest face looking up and the middle of its hole (when it has one).
fn ph_top(m: &forme_poly::Mesh) -> (f64, Option<DVec3>) {
    let f = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.99).max_by(|&a, &b| m.face_centre(a).y.total_cmp(&m.face_centre(b).y).then(m.face_area(a).total_cmp(&m.face_area(b)))).unwrap();
    let hole = m.faces[f].loops.get(1).map(|l| l.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / l.len() as f64);
    (m.face_centre(f).y, hole)
}

/// Romain, 5 Dec., 18 h 37: "Re-Active l'historique dynamique pour Poly
/// comme on avait fait pour NURBS". In the Poly tab by keys and pointer: a
/// block holed by a cylinder (Sub), its top's outer edges bevelled, its top
/// pulled up, then the cylinder moved by the gizmo (the hole moves, the
/// extrusion is made again round it), the bevel made wider (the extrusion
/// stays on it), a corner moved by the gizmo (a Move step), the history in
/// the docked strip: back to a step, a step off, all back, Ctrl + Z / Y,
/// the document read again. Logged in phist.txt, shots phist/NN-…
fn poly_history(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Poly history");
    h.key(Key::F3);
    h.steps(3);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "phist" };

    // 1. a block 40 × 20 × 40 and a cylinder through it, Sub (live)
    let (block, cyl) = {
        let p = h.st.fpoly.as_mut().unwrap();
        p.checkpoint("Create Cube");
        let block = p.scene.add("Block", forme_poly::mesh::cube(40.0, 20.0, 40.0));
        let mut c = forme_poly::mesh::cylinder(4.0, 40.0, 24);
        c.translate(DVec3::new(-8.0, -10.0, 0.0));
        let cyl = p.scene.add("Cylinder", c);
        p.changed();
        p.refresh();
        p.sel_objs = vec![block, cyl];
        p.active = Some(block);
        p.boolean(forme_poly::Op::Sub);
        (block, cyl)
    };
    pt_look(h, Vec3::new(0.0, 12.0, 0.0), 170.0, 0.6, 0.55);
    log.note(h, &format!("a block holed by a cylinder (Sub) · history: {}", ph_steps(h, block)), block, Some(true), "01-sub");

    // 2. Edge mode: the top's four outer edges, Ctrl + B, middle drag
    h.key_now(Key::Num2);
    let m = pt_obj(h, block);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    let es = [DVec3::new(c.x, hi.y, hi.z), DVec3::new(c.x, hi.y, lo.z), DVec3::new(hi.x, hi.y, c.z), DVec3::new(lo.x, hi.y, c.z)];
    for (i, &e) in es.iter().enumerate() {
        pt_click_edge(h, block, pt_edge(&m, e), i > 0);
    }
    pt_keys(h, Modifiers::CTRL, Key::B);
    pt_mid(h, 30.0, false);
    h.key(Key::Enter);
    log.note(h, &format!("the top's four outer edges bevelled (Ctrl + B, middle drag) · history: {}", ph_steps(h, block)), block, Some(true), "02-bevel");

    // 3. Face mode: the top (with its hole) pulled up (Ctrl + E, middle drag)
    h.key_now(Key::Num3);
    let m = pt_obj(h, block);
    let top = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.99).max_by(|&a, &b| m.face_centre(a).y.total_cmp(&m.face_centre(b).y)).unwrap();
    pt_click_face(h, block, top, false);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 60.0, false);
    h.key(Key::Enter);
    let (ty0, hole0) = ph_top(&pt_obj(h, block));
    log.note(h, &format!("the top pulled up (Ctrl + E, middle drag): top at {ty0:.2}, hole at x {:.2} · history: {}", hole0.map(|p| p.x).unwrap_or(f64::NAN), ph_steps(h, block)), block, Some(true), "03-extrude");

    // 4. Object mode: the cylinder picked and dragged along X by its gizmo
    h.key_now(Key::Num4);
    {
        let p = h.st.fpoly.as_mut().unwrap();
        p.sel_objs = vec![cyl];
        p.active = Some(cyl);
    }
    h.key(Key::W);
    h.steps(2);
    if let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let a = c + (ends[0] - c) * 0.8;
        let d = (ends[0] - c).normalize();
        h.drag(pos2(a.x, a.y), pos2(a.x + d.x * 70.0, a.y + d.y * 70.0), 14, true);
        h.steps(2);
    }
    let (ty1, hole1) = ph_top(&pt_obj(h, block));
    let followed = hole1.is_some() && (ty1 - ty0).abs() < 1e-6;
    log.note(h, &format!("the cylinder dragged along X by the gizmo: the hole at x {:.2} (was {:.2}), top at {ty1:.2}{} · history: {}", hole1.map(|p| p.x).unwrap_or(f64::NAN), hole0.map(|p| p.x).unwrap_or(f64::NAN), if followed { ", the extrusion made again round it" } else { " !! the extrusion did not follow" }, ph_steps(h, block)), block, Some(true), "04-tool-moved");
    if !followed {
        log.bad += 1;
    }

    // 5. the bevel made wider (its width in the modifiers card): the
    // extrusion stays on the top it named
    {
        let p = h.st.fpoly.as_mut().unwrap();
        p.sel_objs = vec![block];
        p.active = Some(block);
        p.checkpoint("Bevel width");
        let o = p.scene.get_mut(block).unwrap();
        let w = o.bevels[0].opt.width;
        o.bevels[0].opt.width = w * 2.5;
        p.changed();
        p.refresh();
    }
    h.steps(2);
    let (ty2, _) = ph_top(&pt_obj(h, block));
    log.note(h, &format!("the bevel made 2.5 × wider under the extrusion: top at {ty2:.2} · history: {}", ph_steps(h, block)), block, Some(true), "05-bevel-wider");

    // 6. Vertex mode: a corner of the extrusion's top moved up by the gizmo
    h.key_now(Key::Num1);
    let m = pt_obj(h, block);
    let (_, hi) = m.bounds().unwrap();
    let v = (0..m.pos.len() as u32).filter(|&v| (m.pos[v as usize].y - hi.y).abs() < 1e-6).max_by(|&a, &b| {
        let (p, q) = (m.pos[a as usize], m.pos[b as usize]);
        (p.x + p.z).total_cmp(&(q.x + q.z))
    }).unwrap();
    let p0 = m.pos[v as usize];
    pt_click_vert(h, block, v, false);
    h.key(Key::W);
    h.steps(2);
    let n_undo = h.st.undo_labels().len();
    if let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let a = c + (ends[1] - c) * 0.8;
        let d = (ends[1] - c).normalize();
        h.drag(pos2(a.x, a.y), pos2(a.x + d.x * 40.0, a.y + d.y * 40.0), 12, true);
        h.steps(2);
    }
    let m = pt_obj(h, block);
    let up = m.pos.iter().map(|q| q.y).fold(f64::MIN, f64::max) - p0.y;
    log.note(h, &format!("a top corner dragged up by the gizmo's Y arrow: {up:+.2} mm, {} undo step(s) · history: {}", h.st.undo_labels().len() - n_undo, ph_steps(h, block)), block, Some(true), "06-corner-moved");

    // 7. the history in the docked strip (Object mode, the block picked)
    h.key_now(Key::Num4);
    {
        let p = h.st.fpoly.as_mut().unwrap();
        p.sel_objs = vec![block];
        p.active = Some(block);
    }
    h.key(Key::Q);
    h.steps(3);
    log.note(h, "the block picked in Object mode: its history in the docked strip", block, Some(true), "07-history");

    // 8. the Sub Outliner (common): its rows are the block's steps; the
    // Extrude's row clicked picks the faces it made; then back to the
    // bevel (the steps after it left out, kept), as its menu's Back to here
    let items = h.st.element_items(block);
    eprintln!("phist: the Sub Outliner's rows: {:?}", items.iter().map(|&it| format!("{} ({})", h.st.item_name(it), h.st.item_info(it).1)).collect::<Vec<_>>());
    if let Some(&ext) = items.get(2) {
        h.st.select_item(ext);
        h.steps(3);
        let p = h.st.fpoly.as_ref().unwrap();
        eprintln!("phist: the Extrude's row clicked: mode {:?}, {} faces picked", p.mode, p.sel_faces.len());
        h.shot("phist/07b-step-picked");
        h.key_now(Key::Num4);
        h.steps(2);
    }
    h.st.set_item_marker(block, 2);
    let n = o_steps_len(h.st.fpoly.as_ref().unwrap(), block);
    h.steps(2);
    let (ty3, _) = ph_top(&pt_obj(h, block));
    log.note(h, &format!("back to the bevel ({n} steps): top at {ty3:.2} · history: {}", ph_steps(h, block)), block, Some(true), "08-back-to-bevel");

    // 9. all steps back, the bevel turned off (its row's tick)
    let total = h.st.element_items(block).len();
    h.st.set_item_marker(block, total);
    h.steps(2);
    h.st.toggle_item(nurbs_app::common::Item::Step(block, 1));
    h.steps(2);
    let fails = h.st.fpoly.as_ref().unwrap().failed_steps(block);
    log.note(h, &format!("all steps back, the bevel turned off · history: {} · left out: {fails:?}", ph_steps(h, block)), block, Some(true), "09-bevel-off");

    // 10. Ctrl + Z twice (the bevel on, the marker back), Ctrl + Y twice
    let f_off = pt_obj(h, block).faces.len();
    pt_keys(h, Modifiers::CTRL, Key::Z);
    pt_keys(h, Modifiers::CTRL, Key::Z);
    let f_z = pt_obj(h, block).faces.len();
    log.note(h, &format!("Ctrl + Z twice: {} faces · history: {}", f_z, ph_steps(h, block)), block, Some(true), "10-undo");
    pt_keys(h, Modifiers::CTRL, Key::Y);
    pt_keys(h, Modifiers::CTRL, Key::Y);
    let f_y = pt_obj(h, block).faces.len();
    log.note(h, &format!("Ctrl + Y twice: {} faces (was {f_off}) · history: {}", f_y, ph_steps(h, block)), block, Some(true), "11-redo");
    if f_y != f_off {
        log.bad += 1;
    }
    // turned on again
    h.st.toggle_item(nurbs_app::common::Item::Step(block, 1));
    h.steps(2);

    // 11. the document read again: the same steps, the same mesh
    let before = pt_obj(h, block);
    let doc = h.st.doc.clone();
    let json = serde_json::to_string(&doc).unwrap();
    let back: Doc = serde_json::from_str(&json).unwrap();
    let sc = nurbs_app::fpoly::host::read(&back);
    let ev = sc.evaluate();
    let again = ev.get(&block).map(|e| e.mesh.clone()).unwrap_or_default();
    let same = again.faces.len() == before.faces.len() && (again.volume() - before.volume()).abs() < 1e-6 * before.volume().abs().max(1.0);
    let line = format!("{} the document saved and read again: {} steps, {} faces (on screen {}), volume {:.1} (on screen {:.1})", if same { "  " } else { "!!" }, sc.get(block).map(|o| o.steps().len()).unwrap_or(0), again.faces.len(), before.faces.len(), again.volume(), before.volume());
    eprintln!("phist: {line}");
    log.lines.push(line);
    if !same {
        log.bad += 1;
    }
    h.key_now(Key::Num4);
    {
        let p = h.st.fpoly.as_mut().unwrap();
        p.sel_objs = vec![block];
        p.active = Some(block);
    }
    h.steps(3);
    h.shot("phist/12-end");
    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/phist.txt", h.out), text);
    eprintln!("phist: {} problem line(s)", log.bad);
}

/// Booleans with open surfaces in the Poly tab (Romain, 5 Dec.: "Boolean
/// possible sur surface ouverte"): a plane holed by a cylinder (live, the
/// cylinder moved), a cube cut by a slanted plane (Sub, then Intersect),
/// a box whose top was deleted holed through its walls, a plane mirrored.
/// Logged in popen.txt, shots popen/NN-…
fn poly_open(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::fpoly::state::Prim;
    h.reset(Doc::default(), "Poly open");
    h.key(Key::F3);
    h.steps(3);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "popen" };
    let area = |m: &forme_poly::Mesh| (0..m.faces.len()).map(|f| m.face_area(f)).sum::<f64>();
    let add = |h: &mut Harness, prim: Prim, f: &dyn Fn(&mut forme_poly::Mesh)| -> u32 {
        let p = h.st.fpoly.as_mut().unwrap();
        p.create_at_origin(prim);
        let id = p.sel_objs[0];
        f(&mut p.scene.get_mut(id).unwrap().base);
        p.changed();
        p.refresh();
        id
    };
    let pick = |h: &mut Harness, objs: &[u32]| {
        let p = h.st.fpoly.as_mut().unwrap();
        p.sel_objs = objs.to_vec();
        p.active = objs.first().copied();
    };

    // 1. a plane (30 mm) and a cylinder through it: Sub
    let sheet = add(h, Prim::Plane, &|_| {});
    let cyl = add(h, Prim::Cylinder, &|m| {
        for v in &mut m.pos {
            *v = DVec3::new(v.x * 0.4, v.y * 1.5 - 15.0, v.z * 0.4);
        }
    });
    pick(h, &[sheet, cyl]);
    h.st.fpoly.as_mut().unwrap().boolean(forme_poly::Op::Sub);
    pt_look(h, Vec3::new(0.0, 0.0, 0.0), 110.0, 0.6, 0.75);
    let a1 = area(&pt_obj(h, sheet));
    log.note(h, &format!("a plane 30 × 30 holed by a cylinder r 4 (Sub, live): area {a1:.1} (900 less the hole)"), sheet, Some(false), "01-plane-holed");
    if (a1 - 900.0).abs() < 1.0 {
        log.bad += 1;
    }

    // 2. the cylinder dragged along X by its gizmo: the hole follows, half off
    pick(h, &[cyl]);
    h.key_now(Key::Num4);
    h.key(Key::W);
    h.steps(2);
    if let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let a = c + (ends[0] - c) * 0.8;
        let d = (ends[0] - c).normalize();
        h.drag(pos2(a.x, a.y), pos2(a.x + d.x * 220.0, a.y + d.y * 220.0), 20, true);
        h.steps(2);
    }
    let a2 = area(&pt_obj(h, sheet));
    let cx = h.st.fpoly.as_ref().unwrap().mesh_of(cyl).and_then(|m| m.bounds()).map(|(l, h)| (l.x + h.x) * 0.5).unwrap_or(f64::NAN);
    log.note(h, &format!("the cylinder dragged along X: its centre at x {cx:.2}, the plane's area {a2:.1} (was {a1:.1})"), sheet, Some(false), "02-hole-moved");

    // 3. a cube cut by a plane slanted 20° through it: Sub takes away what
    // lies behind the plane (under it)
    let cube = add(h, Prim::Cube, &|m| m.translate(DVec3::new(60.0, 0.0, 0.0)));
    let cut = add(h, Prim::Plane, &|m| {
        let q = glam::DQuat::from_rotation_x(20f64.to_radians());
        for v in &mut m.pos {
            *v = q * (*v * 1.6) + DVec3::new(60.0, 10.0, 0.0);
        }
    });
    pick(h, &[cube, cut]);
    h.st.fpoly.as_mut().unwrap().boolean(forme_poly::Op::Sub);
    pt_look(h, Vec3::new(60.0, 10.0, 0.0), 120.0, 0.7, 0.45);
    let v3 = pt_obj(h, cube).volume();
    log.note(h, &format!("a cube 20 cut by a plane slanted 20° (Sub): volume {v3:.1} of 8000, the part above kept"), cube, Some(true), "03-cube-cut");

    // 4. the same boolean made Intersect: the part under the plane
    {
        let p = h.st.fpoly.as_mut().unwrap();
        p.checkpoint("Boolean op");
        if let Some(b) = p.scene.get_mut(cube).and_then(|o| o.bools.last_mut()) {
            b.op = forme_poly::Op::Intersect;
        }
        p.changed();
        p.refresh();
    }
    let v4 = pt_obj(h, cube).volume();
    log.note(h, &format!("made Intersect: volume {v4:.1}, with Sub's {:.1} in all", v3 + v4), cube, Some(true), "04-cube-intersect");
    if (v3 + v4 - 8000.0).abs() > 1e-3 {
        log.bad += 1;
    }

    // 5. a cube whose top face is deleted (Face mode, Del), then a cylinder
    // through its walls along X: Sub, the walls holed
    let boxo = add(h, Prim::Cube, &|m| m.translate(DVec3::new(0.0, 0.0, 60.0)));
    pt_look(h, Vec3::new(0.0, 10.0, 60.0), 110.0, 0.6, 0.6);
    h.key_now(Key::Num3);
    let m = pt_obj(h, boxo);
    let top = (0..m.faces.len()).find(|&f| m.face_normal(f).y > 0.99).unwrap();
    pt_click_face(h, boxo, top, false);
    h.key(Key::Delete);
    h.steps(2);
    log.note(h, "a cube's top deleted (Face mode, Del): an open box", boxo, Some(false), "05-box-open");
    let bar = add(h, Prim::Cylinder, &|m| {
        let q = glam::DQuat::from_rotation_z(90f64.to_radians());
        for v in &mut m.pos {
            let w = DVec3::new(v.x * 0.3, (v.y - 10.0) * 1.6, v.z * 0.3);
            *v = q * w + DVec3::new(0.0, 9.0, 60.0);
        }
    });
    h.key_now(Key::Num4);
    pick(h, &[boxo, bar]);
    h.st.fpoly.as_mut().unwrap().boolean(forme_poly::Op::Sub);
    pt_look(h, Vec3::new(0.0, 10.0, 60.0), 110.0, 0.9, 0.6);
    let m = pt_obj(h, boxo);
    log.note(h, &format!("a cylinder r 3 through its walls (Sub): {} open edges (the top's 4 and the two holes)", forme_poly::boolean::open_edges(&m)), boxo, Some(false), "06-box-holed");

    // 6. a plane across X = 0 mirrored (Alt + M, across the world's X): the
    // side holding most of it kept, its image added, the two made one
    let half = add(h, Prim::Plane, &|m| m.translate(DVec3::new(6.0, 0.0, -60.0)));
    pick(h, &[half]);
    pt_look(h, Vec3::new(0.0, 0.0, -60.0), 110.0, 0.4, 0.8);
    let before = area(&pt_obj(h, half));
    pt_keys(h, Modifiers::ALT, Key::M);
    h.steps(2);
    let after = area(&pt_obj(h, half));
    log.note(h, &format!("a plane mirrored (Alt + M): area {after:.1} (was {before:.1})"), half, Some(false), "07-plane-mirrored");

    // 7. Ctrl + Z back to before the box's boolean, then Ctrl + Y as many times
    h.key_now(Key::Num4);
    pick(h, &[boxo]);
    pt_look(h, Vec3::new(0.0, 10.0, 60.0), 110.0, 0.9, 0.6);
    let open = |h: &Harness| forme_poly::boolean::open_edges(&pt_obj(h, boxo));
    let o0 = open(h);
    let mut k = 0;
    while open(h) != 4 && k < 12 {
        pt_keys(h, Modifiers::CTRL, Key::Z);
        k += 1;
    }
    let o1 = open(h);
    for _ in 0..k {
        pt_keys(h, Modifiers::CTRL, Key::Y);
    }
    let o2 = open(h);
    log.note(h, &format!("Ctrl + Z {k} times (to before the box's Sub), Ctrl + Y as many: {o0} → {o1} → {o2} open edges"), boxo, Some(false), "08-undo-redo");
    if o1 != 4 || o2 != o0 {
        log.bad += 1;
    }
    h.steps(2);
    pt_look(h, Vec3::new(0.0, 0.0, 20.0), 220.0, 0.6, 0.55);
    pick(h, &[]);
    h.steps(2);
    h.shot("popen/09-all");
    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/popen.txt", h.out), text);
    eprintln!("popen: {} problem line(s)", log.bad);
}

// ---- p5tools: Live symmetry, Slide, Solidify, Circularize, Array ---------

/// The middle button dragged by `d` points from the view's lower middle
/// (Shift held: a Slide on picked points or edges).
fn p5_mid(h: &mut Harness, d: egui::Vec2, shift: bool) {
    let a = pos2(700.0, 650.0);
    h.hold(if shift { Modifiers::SHIFT } else { Modifiers::NONE });
    h.mpress(a, true);
    for i in 1..=12 {
        h.move_to(a + d * (i as f32 / 12.0));
    }
    h.mpress(a + d, false);
    h.hold(Modifiers::NONE);
    h.steps(1);
}

/// The move gizmo's arrow `axis` dragged `px` points along it.
fn p5_arrow(h: &mut Harness, axis: usize, px: f32) -> bool {
    h.key(egui::Key::W);
    h.steps(2);
    let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() else {
        eprintln!("p5tools: !! no gizmo");
        return false;
    };
    let d = (ends[axis] - c).normalize();
    let a = c + (ends[axis] - c) * 0.8;
    h.drag(pos2(a.x, a.y), pos2(a.x + d.x * px, a.y + d.y * px), 12, true);
    h.steps(2);
    true
}

/// A fresh primitive at x, picked, the camera on it.
fn p5_prim(h: &mut Harness, prim: nurbs_app::fpoly::state::Prim, x: f64) -> u32 {
    h.key(egui::Key::Num4);
    let p = h.st.fpoly.as_mut().unwrap();
    p.create_at_origin(prim);
    let id = p.sel_objs[0];
    p.checkpoint("Move");
    p.scene.get_mut(id).unwrap().base.translate(DVec3::new(x, 0.0, 0.0));
    p.changed();
    p.refresh();
    p.active = Some(id);
    let (lo, hi) = p.mesh_of(id).and_then(|m| m.bounds()).unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 150.0, 0.6, 0.5);
    id
}

/// Romain, 6 Dec., 8 h 39: "Ok pour : Symétrie Live / Slide à la Maya /
/// Solidify / Circulize / Array à la Blender". Each in the Poly tab by
/// keys and pointer (the symmetry switched on and an Array made Radial
/// through the calls their controls make); each gesture logged with the
/// mesh's check in `p5tools.txt`, shots `p5tools/NN-…`.
fn poly_five(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::fpoly::state::Prim;
    use nurbs_app::fpoly::sym::{SymSpace, Symmetry};
    h.reset(Doc::default(), "Poly five tools");
    h.key(Key::F3);
    h.steps(3);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "p5tools" };
    let (x, y, z) = (DVec3::X, DVec3::Y, DVec3::Z);

    // 1. Live symmetry across the object's X: a face picked brings its
    // twin, the gizmo moves both the mirrored way; points likewise
    let o = pt_cube(h, 0.0);
    h.st.fpoly.as_mut().unwrap().set_symmetry(Some(Symmetry { axis: 0, space: SymSpace::Object }));
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, x), false);
    let n = h.st.fpoly.as_ref().unwrap().sel_faces.len();
    log.note(h, &format!("symmetry X (Object) on, a click on the +X face: {n} faces picked (its twin)"), o, Some(true), "01-sym-faces");
    p5_arrow(h, 0, 40.0);
    let (lo, hi) = pt_obj(h, o).bounds().unwrap();
    log.note(h, &format!("the X arrow dragged out: x from {:.2} to {:.2} (both sides)", lo.x, hi.x), o, Some(true), "02-sym-move");
    if (lo.x + hi.x).abs() > 1e-6 || hi.x < 10.5 {
        log.bad += 1;
        log.lines.push("!! the two sides did not move the mirrored way".into());
    }
    h.key(Key::Q);
    h.key_now(Key::Num1);
    let m = pt_obj(h, o);
    let (_, hi) = m.bounds().unwrap();
    let corner = (0..m.pos.len() as u32).min_by(|&a, &b| (m.pos[a as usize] - DVec3::new(hi.x, hi.y, hi.z)).length().total_cmp(&(m.pos[b as usize] - DVec3::new(hi.x, hi.y, hi.z)).length())).unwrap();
    pt_click_vert(h, o, corner, false);
    let n = h.st.fpoly.as_ref().unwrap().sel_verts.len();
    p5_arrow(h, 1, 30.0);
    let m = pt_obj(h, o);
    let up: Vec<String> = m.pos.iter().filter(|p| p.y > hi.y + 0.1).map(|p| format!("({:.2}, {:.2}, {:.2})", p.x, p.y, p.z)).collect();
    log.note(h, &format!("a top corner clicked ({n} points picked), the Y arrow dragged up: {} up {}", up.len(), up.join(" ")), o, Some(true), "03-sym-points");
    h.key(Key::Q);
    h.st.fpoly.as_mut().unwrap().set_symmetry(None);

    // 2. Slide: a loop round the sides (S, Ctrl + click), picked by a
    // double-click; Shift + right: the list under the menu, Slide; the
    // middle button slides it; Shift + middle drag slides a point
    let o = pt_cube(h, 60.0);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    h.key(Key::S);
    h.steps(1);
    let at = pt_screen(h, DVec3::new(hi.x - 1.0, c.y, hi.z));
    h.hold(Modifiers::CTRL);
    h.move_to(at);
    h.click(at);
    h.hold(Modifiers::NONE);
    h.key(Key::Enter);
    h.key_now(Key::Num2);
    let e = pt_screen(h, DVec3::new(c.x, c.y, hi.z));
    // half a second after the Knife's click (else egui counts a triple click)
    h.steps(30);
    h.click(e);
    h.click(e);
    h.steps(2);
    let n = h.st.fpoly.as_ref().unwrap().sel_edges.len();
    log.note(h, &format!("a loop cut round the sides, double-clicked: {n} edges picked"), o, Some(true), "04-loop");
    h.hold(Modifiers::SHIFT);
    h.rpress(e, true);
    h.steps(18);
    let to = e + egui::vec2(0.0, 117.0);
    for i in 1..=8 {
        h.move_to(e + (to - e) * (i as f32 / 8.0));
    }
    h.steps(2);
    h.shot("p5tools/05-menu-list");
    h.rpress(to, false);
    h.hold(Modifiers::NONE);
    h.steps(2);
    p5_mid(h, egui::vec2(0.0, -50.0), false);
    let ys: Vec<String> = {
        let m = pt_obj(h, o);
        let p = h.st.fpoly.as_ref().unwrap();
        p.sel_edges.iter().flat_map(|&(a, b)| [a, b]).map(|v| format!("{:.2}", m.pos[v as usize].y)).collect()
    };
    log.note(h, &format!("Shift + right, Slide in the list, then the middle button up: the loop at y {}", ys.join(" ")), o, Some(true), "06-slide-edges");
    p5_mid(h, egui::vec2(0.0, 30.0), true);
    log.note(h, "Shift + middle drag down: a second Slide, back a little", o, Some(true), "07-slide-again");
    // a point of the front face's loop edge slid along the edge going right
    h.key_now(Key::Num1);
    let m = pt_obj(h, o);
    let (_, hi) = m.bounds().unwrap();
    let pts: Vec<u32> = (0..m.pos.len() as u32).filter(|&v| (m.pos[v as usize].z - hi.z).abs() < 1e-6 && m.pos[v as usize].y > lo.y + 1e-6 && m.pos[v as usize].y < hi.y - 1e-6).collect();
    let left = pts.iter().copied().min_by(|&a, &b| m.pos[a as usize].x.total_cmp(&m.pos[b as usize].x)).unwrap();
    pt_click_vert(h, o, left, false);
    let before = pt_obj(h, o).pos[left as usize];
    p5_mid(h, egui::vec2(0.0, -40.0), true);
    let after = pt_obj(h, o).pos[left as usize];
    log.note(h, &format!("Vertex mode, the loop's front left point, Shift + middle drag up: moved ({:+.2}, {:+.2}, {:+.2}) along its edge", after.x - before.x, after.y - before.y, after.z - before.z), o, Some(true), "08-slide-point");

    // 3. Circularize: the top inset, crossed (Shift + C), its four quads
    // made round (Alt + C), smaller by the middle button, pulled up
    let o = pt_cube(h, 120.0);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    h.key(Key::I);
    pt_mid(h, -20.0, false);
    h.key(Key::Enter);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let top = m.bounds().unwrap().1.y;
    let mut tops: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.99 && (m.face_centre(f).y - top).abs() < 1e-6).collect();
    // the four nearest the top's middle (the ring's quads lie round them)
    let (lo, hi) = m.bounds().unwrap();
    let mid = (lo + hi) * 0.5;
    let off = |f: usize| {
        let c = m.face_centre(f);
        (c.x - mid.x).hypot(c.z - mid.z)
    };
    tops.sort_by(|&a, &b| off(a).total_cmp(&off(b)));
    for (i, &f) in tops.iter().take(4).enumerate() {
        pt_click_face(h, o, f, i > 0);
    }
    log.note(h, &format!("the top inset and crossed (I, Shift + C), its {} middle quads picked", h.st.fpoly.as_ref().unwrap().sel_faces.len()), o, Some(true), "09-crossed");
    pt_keys(h, Modifiers::ALT, Key::C);
    log.note(h, "Alt + C: their border on a circle", o, Some(true), "10-circularize");
    pt_mid(h, -40.0, false);
    log.note(h, "the middle button: a smaller circle", o, Some(true), "11-circle-smaller");
    h.key(Key::Enter);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 70.0, false);
    h.key(Key::Enter);
    log.note(h, "Ctrl + E, the middle button: a round boss", o, Some(true), "12-boss");

    // 4. Solidify: a plane given a thickness (Alt + S), thicker by the
    // middle button; a box whose top was deleted, hollow with even walls
    let o = p5_prim(h, Prim::Plane, 180.0);
    pt_keys(h, Modifiers::ALT, Key::S);
    log.note(h, "a plane, Alt + S", o, Some(true), "13-solidify-plane");
    pt_mid(h, 60.0, false);
    log.note(h, "the middle button: thicker", o, Some(true), "14-solidify-thicker");
    h.key(Key::Enter);
    let o = pt_cube(h, 240.0);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    h.key(Key::Delete);
    h.steps(2);
    h.key_now(Key::Num4);
    pt_keys(h, Modifiers::ALT, Key::S);
    let v = pt_obj(h, o).volume();
    log.note(h, &format!("a cube's top deleted, Alt + S: volume {v:.1} mm³ (walls all round)"), o, Some(true), "15-solidify-box");
    let (lo, hi) = pt_obj(h, o).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 110.0, 0.6, 1.0);
    h.shot("p5tools/16-solidify-box-above");

    // 5. Array: Ctrl + Shift + D, more copies by the middle button, a face
    // of the fourth copy inset and pushed in (made on the source: every
    // copy has it), then made Radial
    let o = pt_cube(h, 320.0);
    pt_keys(h, Modifiers::CTRL | Modifiers::SHIFT, Key::D);
    log.note(h, "Ctrl + Shift + D: an Array of 3", o, Some(true), "17-array");
    pt_mid(h, 48.0, false);
    let (lo, hi) = pt_obj(h, o).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 240.0, 0.35, 0.45);
    log.note(h, &format!("the middle button: x from {:.1} to {:.1}", lo.x, hi.x), o, Some(true), "18-array-more");
    h.key(Key::Enter);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let fronts: Vec<usize> = {
        let mut f: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).z > 0.99).collect();
        f.sort_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x));
        f
    };
    let fourth = fronts[3.min(fronts.len() - 1)];
    pt_click_face(h, o, fourth, false);
    h.key(Key::I);
    h.key(Key::Enter);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, -50.0, false);
    h.key(Key::Enter);
    let p = h.st.fpoly.as_ref().unwrap();
    let steps: Vec<String> = p.scene.get(o).unwrap().edits.iter().map(|e| e.op.name().to_string()).collect();
    log.note(h, &format!("the fourth copy's front inset and pushed in: made on the source (steps {})", steps.join(", ")), o, Some(true), "19-array-edit");
    {
        use forme_poly::tools::{Array, ArrayKind};
        let p = h.st.fpoly.as_mut().unwrap();
        let key = p.scene.get(o).unwrap().edits.iter().find(|e| matches!(e.op, forme_poly::history::EditOp::Array(_))).unwrap().key;
        let a = match p.edit_op(o, key) {
            Some(forme_poly::history::EditOp::Array(a)) => a.clone(),
            _ => unreachable!(),
        };
        p.last = Some(nurbs_app::fpoly::state::Last::Array { obj: o, key, a: a.clone(), more: vec![] });
        p.last_picked = Some(p.picked());
        let (mid, size) = p.array_source().unwrap();
        p.set_array(Array { kind: ArrayKind::Radial, count: 8, axis: [0.0, 1.0, 0.0], centre: (mid - x * size.x.max(size.z) * 1.6).to_array(), angle: 360.0, ..a });
    }
    let (lo, hi) = pt_obj(h, o).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 220.0, 0.6, 0.9);
    log.note(h, "its card: Radial, 8 round Y", o, Some(true), "20-array-radial");
    let _ = z;

    pt_look(h, Vec3::new(180.0, 10.0, 0.0), 420.0, 0.5, 0.6);
    h.key_now(Key::Num4);
    h.shot("p5tools/21-all");
    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/p5tools.txt", h.out), text);
    eprintln!("p5tools: {} problem line(s)", log.bad);
}

// ---- p6list: Romain's list of 6 Dec., 12 h 53 ---------------------------

/// Romain, 6 Dec., 12 h 53: Tab Raycast (Softimage's), the middle button
/// taking a gizmo's axis, XSI's look, the Extrude's inset dot, Connect
/// without its slide, Edge mode's pre-selection from afar, the bevel's
/// corners as Maya's (his cube), Ctrl + G / Ctrl + Shift + G, the Array
/// from the selection bar. By keys and pointer, each gesture logged with
/// the mesh's check in `p6list.txt`, shots `p6list/NN-…`.
fn poly_six(h: &mut Harness) {
    use egui::Key;
    use nurbs_app::fpoly::state::{Hover, Last};
    h.reset(Doc::default(), "Poly list of 6 Dec.");
    h.key(Key::F3);
    h.steps(30);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "p6list" };
    let (x, y, z) = (DVec3::X, DVec3::Y, DVec3::Z);
    let bad = |log: &mut PtLog, ok: bool, what: &str| {
        if !ok {
            log.bad += 1;
            log.lines.push(format!("!! {what}"));
            eprintln!("p6list: !! {what}");
        }
    };

    // 1. Tab held: Raycast (Softimage's supra mode, 15 h 48: "un maintien
    // pas un switch"), the selection painted under a stroke (faces, then
    // edges); Tab let go: the rectangle
    let o = pt_cube(h, 0.0);
    h.key_now(Key::Num3);
    h.key_now(Key::Tab);
    h.steps(2);
    let tapped = h.st.fpoly.as_ref().unwrap().raycast;
    bad(&mut log, !tapped, "Tab pressed and let go left Raycast on");
    h.key_hold(Key::Tab, true);
    h.steps(2);
    let on = h.st.fpoly.as_ref().unwrap().raycast;
    bad(&mut log, on, "Tab held did not turn Raycast on");
    let m = pt_obj(h, o);
    let (a, b, c) = (pt_screen(h, m.face_centre(pt_face(&m, y))), pt_screen(h, m.face_centre(pt_face(&m, z))), pt_screen(h, m.face_centre(pt_face(&m, x))));
    h.press(a, true);
    for i in 1..=12 {
        h.move_to(a + (b - a) * (i as f32 / 12.0));
    }
    for i in 1..=12 {
        h.move_to(b + (c - b) * (i as f32 / 12.0));
    }
    h.shot("p6list/01-raycast-stroke");
    h.press(c, false);
    h.steps(2);
    let n = h.st.fpoly.as_ref().unwrap().sel_faces.len();
    bad(&mut log, n == 3, &format!("the stroke over the top, front and right faces picked {n} faces"));
    log.note(h, &format!("Tab held (Raycast on: {on}; a tap left it on: {tapped}), a stroke over the top, the front and the right faces: {n} faces picked"), o, Some(true), "02-raycast-faces");
    h.key_now(Key::Num2);
    let top_front = pt_edge(&m, DVec3::new(m.face_centre(pt_face(&m, z)).x, m.bounds().unwrap().1.y, m.bounds().unwrap().1.z));
    let (p0, p1) = (pt_screen(h, m.pos[top_front.0 as usize]), pt_screen(h, m.pos[top_front.1 as usize]));
    let (s0, s1) = (p0 + (p1 - p0) * 0.15, p0 + (p1 - p0) * 0.85);
    h.drag(s0, s1, 14, true);
    h.steps(2);
    let es = h.st.fpoly.as_ref().unwrap().sel_edges.clone();
    let has = es.iter().any(|&(a, b)| forme_poly::mesh::ekey(a, b) == forme_poly::mesh::ekey(top_front.0, top_front.1));
    bad(&mut log, has, "the stroke along the top front edge did not pick it");
    log.note(h, &format!("Edge mode, a stroke along the top front edge: {} edges picked (that one: {has})", es.len()), o, Some(true), "03-raycast-edges");
    h.key_hold(Key::Tab, false);
    h.steps(2);
    let off = !h.st.fpoly.as_ref().unwrap().raycast;
    bad(&mut log, off, "Tab let go did not turn Raycast off");

    // 2. The middle button on a gizmo's arrow: that axis taken (yellow),
    // the drag moves along it only
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    h.key(Key::W);
    h.steps(2);
    let top0 = pt_obj(h, o).face_centre(pt_face(&pt_obj(h, o), y));
    if let Some((c, ends)) = h.st.fpoly.as_ref().unwrap().gizmo_axes() {
        let d = (ends[1] - c).normalize();
        let a = c + (ends[1] - c) * 0.8;
        let a = pos2(a.x, a.y);
        h.mpress(a, true);
        for i in 1..=10 {
            h.move_to(a + egui::vec2(d.x, d.y) * (4.0 * i as f32) + egui::vec2(12.0 * i as f32 / 10.0, 0.0));
        }
        h.shot("p6list/04-mmb-axis");
        h.mpress(a + egui::vec2(d.x, d.y) * 40.0 + egui::vec2(12.0, 0.0), false);
        h.steps(2);
    } else {
        bad(&mut log, false, "no gizmo for the middle button");
    }
    let top1 = pt_obj(h, o).face_centre(pt_face(&pt_obj(h, o), y));
    let dv = top1 - top0;
    bad(&mut log, dv.y > 0.5 && dv.x.abs() < 1e-6 && dv.z.abs() < 1e-6, &format!("the middle drag on the Y arrow moved the top by {dv:?}"));
    log.note(h, &format!("W, the middle button pressed on the Y arrow and dragged (a little sideways too): the top moved ({:+.2}, {:+.2}, {:+.2})", dv.x, dv.y, dv.z), o, Some(true), "05-mmb-moved");
    h.key(Key::Q);

    // 3. XSI's look: Object mode, a white-yellow wire on the object picked,
    // the edges behind it hidden
    h.key_now(Key::Num4);
    let m = pt_obj(h, o);
    let at = pt_screen(h, m.face_centre(pt_face(&m, z)));
    h.move_to(at + egui::vec2(300.0, 0.0));
    h.click(at);
    h.move_to(at + egui::vec2(300.0, 200.0));
    h.steps(2);
    log.note(h, "Object mode, the cube clicked: its wire yellow, no edge seen through it", o, Some(true), "06-xsi-object");
    h.key_now(Key::Num2);
    let m = pt_obj(h, o);
    pt_click_edge(h, o, pt_edge(&m, DVec3::new(m.bounds().unwrap().1.x, m.face_centre(pt_face(&m, x)).y, m.bounds().unwrap().1.z)), false);
    let hov = pt_screen(h, m.face_centre(pt_face(&m, z)));
    h.move_to(hov);
    h.steps(2);
    let hv = h.st.fpoly.as_ref().unwrap().hover.clone();
    bad(&mut log, matches!(hv, Hover::Edge(..)), &format!("Edge mode, the pointer in the middle of the front face: hover {hv:?}"));
    log.note(h, &format!("Edge mode, an edge picked (red), the pointer in the middle of the front face, far from its edges: pre-selected {}", if matches!(hv, Hover::Edge(..)) { "its nearest edge (light red)" } else { "nothing" }), o, Some(true), "07-edge-preselect");

    // 4. The Extrude's inset dot: Ctrl + E on the top, pulled up, then the
    // dot dragged in
    h.key_now(Key::Num3);
    let o = pt_cube(h, 60.0);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 60.0, false);
    h.steps(2);
    let dot = h.st.fpoly.as_ref().unwrap().extrude_dot();
    bad(&mut log, dot.is_some(), "no inset dot on the extrusion");
    if let Some((_, w, k)) = dot {
        let a = pt_screen(h, k);
        h.move_to(a);
        h.steps(2);
        log.note(h, "Ctrl + E on the top, the middle button: pulled up; the pointer on the inset dot", o, Some(true), "08-extrude-dot");
        let b = pt_screen(h, k + w * 4.0);
        h.drag(a, b, 12, false);
        h.shot("p6list/09-inset-drag");
        h.press(b, false);
        h.steps(2);
    }
    let off = match &h.st.fpoly.as_ref().unwrap().last {
        Some(Last::Extrude { off, .. }) => *off,
        _ => -1.0,
    };
    let m = pt_obj(h, o);
    let t = pt_face(&m, y);
    bad(&mut log, off > 1.0, &format!("the dot dragged in: inset {off:.2}"));
    log.note(h, &format!("the dot dragged 4 mm in: inset {off:.2} mm, the top {:.2} mm² (20 × 20 before)", m.face_area(t)), o, Some(true), "10-extrude-inset");
    h.key(Key::Enter);

    // 5. Connect with no slide: two opposite edges of the front, Shift + C,
    // the middle button: more segments, evenly spaced
    let o = pt_cube(h, 120.0);
    h.key_now(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let cx = (lo.x + hi.x) * 0.5;
    let e1 = pt_edge(&m, DVec3::new(cx, hi.y, hi.z));
    let e2 = pt_edge(&m, DVec3::new(cx, lo.y, hi.z));
    pt_click_edge(h, o, e1, false);
    pt_click_edge(h, o, e2, true);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    log.note(h, "Edge mode, the front's top and bottom edges, Shift + C: one line across", o, Some(true), "11-connect");
    pt_mid(h, 50.0, false);
    let segs = match &h.st.fpoly.as_ref().unwrap().last {
        Some(Last::Connect { segs, .. }) => *segs,
        _ => 0,
    };
    let m = pt_obj(h, o);
    let mut xs: Vec<f64> = m.pos.iter().filter(|p| (p.y - hi.y).abs() < 1e-6 && (p.z - hi.z).abs() < 1e-6).map(|p| p.x).collect();
    xs.sort_by(|a, b| a.total_cmp(b));
    let gaps: Vec<String> = xs.windows(2).map(|w| format!("{:.2}", w[1] - w[0])).collect();
    bad(&mut log, segs >= 3, &format!("the middle drag gave {segs} segments"));
    log.note(h, &format!("the middle button right: {segs} segments, the top edge's pieces {} mm (even: no slide)", gaps.join(" ")), o, Some(true), "12-connect-segments");
    h.key(Key::Enter);

    // 6. His cube of 6 Dec.: the corners where the rounds meet edges not
    // bevelled, quads round a pole as Maya's
    let his: forme_poly::scene::Object = serde_json::from_str(include_str!("../../../forme-poly/tests/data/cube-6dec.json")).unwrap();
    // a cube made by the app (its id the document's), then given his
    // cube's base and steps, moved as a whole 420 mm along X
    let o = pt_cube(h, 420.0);
    {
        let p = h.st.fpoly.as_mut().unwrap();
        p.checkpoint("His cube");
        let ob = p.scene.get_mut(o).unwrap();
        ob.name = his.name.clone();
        ob.base = his.base.clone();
        ob.bools = his.bools.clone();
        ob.bevels = his.bevels.clone();
        ob.edits = his.edits.clone();
        ob.next_key = his.next_key;
        ob.marker = None;
        ob.transform(&|q| q + DVec3::new(420.0, 0.0, 0.0), glam::DMat3::IDENTITY);
        p.changed();
        p.refresh();
        p.active = Some(o);
        p.sel_objs = vec![o];
    }
    h.key_now(Key::Num4);
    let m = pt_obj(h, o);
    let tris = m.faces.iter().filter(|f| f.loops[0].len() == 3).count();
    bad(&mut log, tris == 0, &format!("his cube has {tris} triangles"));
    let (lo, hi) = m.bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 230.0, 0.6, 0.45);
    log.note(h, &format!("his cube of 6 Dec. (19 edges bevelled at 2.09 in 2 segments): {tris} triangles"), o, Some(true), "13-his-cube");
    pt_look(h, Vec3::new(21.2 + 420.0, 70.3, 5.9), 9.0, 0.75, 0.6);
    h.shot("p6list/14-corner-t");
    pt_look(h, Vec3::new(-21.2 + 420.0, 50.6, 5.9), 9.0, -0.75, 0.6);
    h.shot("p6list/15-corner-foot");

    // 7. Ctrl + G: two cubes grouped (closed: a click takes both), then
    // Ctrl + Shift + G
    let a = pt_cube(h, 180.0);
    let b = pt_cube(h, 215.0);
    pt_look(h, Vec3::new(197.5, 10.0, 0.0), 200.0, 0.6, 0.5);
    h.key_now(Key::Num4);
    let (ma, mb) = (pt_obj(h, a), pt_obj(h, b));
    let (qa, qb) = (pt_screen(h, ma.face_centre(pt_face(&ma, z))), pt_screen(h, mb.face_centre(pt_face(&mb, z))));
    h.click(qa);
    h.hold(Modifiers::SHIFT);
    h.click(qb);
    h.hold(Modifiers::NONE);
    pt_keys(h, Modifiers::CTRL, Key::G);
    let groups = h.st.doc.groups.len();
    h.click(pos2(1300.0, 820.0));
    h.steps(2);
    h.click(qa);
    h.steps(2);
    let both = h.st.fpoly.as_ref().unwrap().sel_objs.len();
    bad(&mut log, groups == 1 && both == 2, &format!("Ctrl + G: {groups} groups, a click took {both} objects"));
    log.note(h, &format!("two cubes picked, Ctrl + G: {groups} group; a click on one takes {both}"), a, Some(true), "16-group");
    pt_keys(h, Modifiers::CTRL | Modifiers::SHIFT, Key::G);
    let groups = h.st.doc.groups.len();
    bad(&mut log, groups == 0, "Ctrl + Shift + G left a group");
    log.note(h, &format!("Ctrl + Shift + G: {groups} group"), a, Some(true), "17-ungroup");

    // 8. The Array from the selection bar's button
    h.click(pos2(1300.0, 820.0));
    h.click(qb);
    h.steps(3);
    let btn = h.ctx.data(|d| d.get_temp::<Pos2>(egui::Id::new("ctx-array")));
    bad(&mut log, btn.is_some(), "no Array button in the selection bar");
    if let Some(at) = btn {
        h.move_to(at);
        h.steps(2);
        h.shot("p6list/18-bar-array-button");
        h.click(at);
        h.steps(3);
    }
    let arr = h.st.fpoly.as_ref().unwrap().scene.get(b).map(|o| o.edits.iter().any(|e| matches!(e.op, forme_poly::history::EditOp::Array(_)))).unwrap_or(false);
    bad(&mut log, arr, "the bar's Array button made no Array");
    let (lo, hi) = pt_obj(h, b).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 220.0, 0.5, 0.45);
    log.note(h, &format!("the second cube, the bar's Array button: an Array {arr}, x from {:.1} to {:.1}", lo.x, hi.x), b, Some(true), "19-bar-array");

    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/p6list.txt", h.out), text);
    eprintln!("p6list: {} problem line(s)", log.bad);
}

/// Romain, 6 Dec., 15 h 48: Raycast held (no buttons, no trail, the
/// arrow for a cursor), the symmetry's plane drawn as the Forme tab's
/// Mirror plane, border edges thick and blue (XSI), the Array with
/// Plasticity's grips and its attribute window. By keys and pointer, each
/// gesture logged in `p6b.txt`, shots `p6b/NN-…`.
fn poly_six_b(h: &mut Harness) {
    use egui::Key;
    use forme_poly::history::EditOp;
    use forme_poly::tools::{Array, ArrayKind};
    use nurbs_app::fpoly::arrays::Grip;
    use nurbs_app::fpoly::state::Prim;
    use nurbs_app::fpoly::sym::{SymSpace, Symmetry};
    h.reset(Doc::default(), "Poly list of 6 Dec., 15 h 48");
    h.key(Key::F3);
    h.steps(30);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "p6b" };
    let y = DVec3::Y;
    let bad = |log: &mut PtLog, ok: bool, what: &str| {
        if !ok {
            log.bad += 1;
            log.lines.push(format!("!! {what}"));
            eprintln!("p6b: !! {what}");
        }
    };
    // the object's Array step (none: an empty one, count 0)
    let array_of = |h: &Harness, o: u32| -> Array {
        let none = Array { kind: ArrayKind::Linear, count: 0, axis: [1.0, 0.0, 0.0], rel: 0.0, gap: 0.0, angle: 0.0, centre: [0.0; 3], merge: false };
        h.st.fpoly.as_ref().unwrap().scene.get(o).and_then(|o| {
            o.edits.iter().find_map(|e| match &e.op {
                EditOp::Array(a) => Some(a.clone()),
                _ => None,
            })
        }).unwrap_or(none)
    };
    let grip = |h: &Harness, g: Grip| -> Option<Pos2> { h.st.fpoly.as_ref().unwrap().array_grips().iter().find(|x| x.grip == g).map(|x| pt_screen(h, x.at)) };

    // 1. Raycast held: Tab down, the pointer over the cube (the arrow, no
    // ring, no trail), a stroke; let go: off
    let o = pt_cube(h, 0.0);
    h.key_now(Key::Num3);
    let m = pt_obj(h, o);
    let a = pt_screen(h, m.face_centre(pt_face(&m, y)));
    let b = pt_screen(h, m.face_centre(pt_face(&m, DVec3::Z)));
    h.move_to(a);
    h.key_hold(Key::Tab, true);
    h.press(a, true);
    for i in 1..=10 {
        h.move_to(a + (b - a) * (i as f32 / 10.0));
    }
    let on = h.st.fpoly.as_ref().unwrap().raycast;
    bad(&mut log, on, "Tab held did not turn Raycast on");
    h.shot("p6b/01-raycast-held");
    h.press(b, false);
    h.key_hold(Key::Tab, false);
    h.steps(2);
    let n = h.st.fpoly.as_ref().unwrap().sel_faces.len();
    let off = !h.st.fpoly.as_ref().unwrap().raycast;
    bad(&mut log, n == 2 && off, &format!("Raycast held: {n} faces, off after: {off}"));
    log.note(h, &format!("Tab held, a stroke from the top to the front: {n} faces picked, no ring, no trail; Tab let go: Raycast off ({off})"), o, Some(true), "02-raycast-let-go");

    // 2. The symmetry's plane: World X through the origin, then Object X
    // through a cube moved off it
    h.key_now(Key::Num4);
    h.st.fpoly.as_mut().unwrap().set_symmetry(Some(Symmetry { axis: 0, space: SymSpace::World }));
    pt_look(h, Vec3::new(0.0, 10.0, 0.0), 170.0, 0.7, 0.45);
    log.note(h, "symmetry X (World): its plane drawn red, dashed, round the objects", o, Some(true), "03-sym-world");
    let o2 = pt_cube(h, 70.0);
    h.st.fpoly.as_mut().unwrap().sel_faces.clear();
    h.st.fpoly.as_mut().unwrap().set_symmetry(Some(Symmetry { axis: 2, space: SymSpace::Object }));
    h.key_now(Key::Num3);
    pt_look(h, Vec3::new(70.0, 10.0, 0.0), 150.0, 0.7, 0.45);
    log.note(h, "symmetry Z (Object) on the second cube: its plane blue through its middle", o2, Some(true), "04-sym-object");
    h.st.fpoly.as_mut().unwrap().set_symmetry(None);
    h.steps(2);

    // 3. Border edges: a cube's top deleted, a plane
    h.key_now(Key::Num3);
    let m = pt_obj(h, o2);
    pt_click_face(h, o2, pt_face(&m, y), false);
    h.key(Key::Delete);
    h.steps(2);
    let nb = nurbs_app::fpoly::draw::borders(&pt_obj(h, o2)).len();
    bad(&mut log, nb == 4, &format!("the open box has {nb} border edges"));
    pt_look(h, Vec3::new(70.0, 10.0, 0.0), 130.0, 0.7, 0.8);
    log.note(h, &format!("the second cube's top deleted: {nb} border edges, thick and blue"), o2, Some(false), "05-borders-box");
    let pl = p5_prim(h, Prim::Plane, 150.0);
    let np = nurbs_app::fpoly::draw::borders(&pt_obj(h, pl)).len();
    bad(&mut log, np >= 4, &format!("the plane has {np} border edges"));
    h.key_now(Key::Num4);
    let m = pt_obj(h, pl);
    h.click(pt_screen(h, m.face_centre(0)));
    log.note(h, &format!("a plane, picked in Object mode: {np} border edges blue over its yellow wire"), pl, Some(false), "06-borders-plane");
    let nc = nurbs_app::fpoly::draw::borders(&pt_obj(h, o)).len();
    bad(&mut log, nc == 0, &format!("the closed cube has {nc} border edges"));

    // 4. The Array (Ctrl + Shift + D): its grips and its window beside it
    let c = pt_cube(h, 260.0);
    h.key_now(Key::Num4);
    pt_keys(h, Modifiers::CTRL | Modifiers::SHIFT, Key::D);
    h.steps(3);
    let (lo, hi) = pt_obj(h, c).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 200.0, 0.45, 0.45);
    let open = h.st.fpoly.as_ref().unwrap().open_array().is_some();
    let gs = h.st.fpoly.as_ref().unwrap().array_grips().len();
    bad(&mut log, open && gs == 2, &format!("the Array open: {open}, {gs} grips"));
    let a0 = array_of(h, c);
    log.note(h, &format!("Ctrl + Shift + D: an Array of {} ({} grips, its window beside it, no move gizmo)", a0.count, gs), c, Some(true), "07-array-open");
    // the step's square dragged out along X
    if let Some(s) = grip(h, Grip::Step) {
        h.move_to(s);
        h.steps(2);
        h.shot("p6b/08-step-hover");
        h.drag(s, s + egui::vec2(60.0, 0.0), 12, false);
        h.shot("p6b/09-step-drag");
        h.press(s + egui::vec2(60.0, 0.0), false);
        h.steps(2);
    } else {
        bad(&mut log, false, "no step grip");
    }
    let a1 = array_of(h, c);
    bad(&mut log, a1.gap > a0.gap + 1.0, &format!("the step dragged: gap {:.2} → {:.2}", a0.gap, a1.gap));
    log.note(h, &format!("the step's square dragged 60 points right: gap {:.2} → {:.2} mm", a0.gap, a1.gap), c, Some(true), "10-step-done");
    // the count's arrow pulled out
    let (lo, hi) = pt_obj(h, c).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3() + Vec3::new(40.0, 0.0, 0.0), 300.0, 0.45, 0.45);
    if let Some(s) = grip(h, Grip::Count) {
        let to = s + egui::vec2(160.0, 0.0);
        h.drag(s, to, 16, false);
        h.shot("p6b/11-count-drag");
        h.press(to, false);
        h.steps(2);
    } else {
        bad(&mut log, false, "no count grip");
    }
    let a2 = array_of(h, c);
    bad(&mut log, a2.count > a1.count, &format!("the count's arrow pulled: {} → {}", a1.count, a2.count));
    let (lo, hi) = pt_obj(h, c).bounds().unwrap();
    pt_look(h, ((lo + hi) * 0.5).as_vec3(), 360.0, 0.45, 0.45);
    log.note(h, &format!("the arrow pulled out 160 points: {} → {} copies, x from {:.1} to {:.1}", a1.count, a2.count, lo.x, hi.x), c, Some(true), "12-count-done");
    // one undo step per drag
    pt_keys(h, Modifiers::CTRL, Key::Z);
    h.steps(3);
    let a3 = array_of(h, c);
    bad(&mut log, a3.count == a1.count && (a3.gap - a1.gap).abs() < 1e-9, &format!("Ctrl + Z after the count drag: {} copies, gap {:.2}", a3.count, a3.gap));
    log.note(h, &format!("Ctrl + Z: back to {} copies, gap {:.2} (one step per drag)", a3.count, a3.gap), c, Some(true), "13-undo");
    pt_keys(h, Modifiers::CTRL, Key::Y);
    h.steps(3);

    // 5. Radial (its window's switch, set here as a click would): the
    // first copy's square sets the count, the arrow the angle, the dot the
    // centre
    {
        let p = h.st.fpoly.as_mut().unwrap();
        if let Some((obj, key, a)) = p.open_array() {
            let (mid, size) = p.array_source().unwrap();
            p.checkpoint("Array");
            p.set_array(Array { kind: ArrayKind::Radial, count: 6, axis: [0.0, 1.0, 0.0], centre: (mid - DVec3::X * size.x.max(size.z) * 1.8).to_array(), angle: 360.0, ..a });
            let _ = (obj, key);
        } else {
            log.bad += 1;
            log.lines.push("!! the Array was not open for Radial".into());
        }
    }
    h.steps(3);
    let ar = array_of(h, c);
    let ctr = DVec3::from_array(ar.centre);
    // far enough that the arc's arrow is not under the help box
    pt_look(h, ctr.as_vec3() + Vec3::new(10.0, 10.0, 0.0), 380.0, 0.6, 1.0);
    log.note(h, &format!("Radial, {} round Y: the first copy's square, the arc's arrow, the centre's dot", ar.count), c, Some(true), "14-radial");
    if let (Some(s), Some(cs)) = (grip(h, Grip::Count), Some(pt_screen(h, ctr))) {
        // turned closer to the source: more copies
        let v = s - cs;
        let rot = |v: egui::Vec2, t: f32| egui::vec2(v.x * t.cos() - v.y * t.sin(), v.x * t.sin() + v.y * t.cos());
        let mut last = s;
        for i in 1..=12 {
            last = cs + rot(v, 0.5 * i as f32 / 12.0);
            if i == 1 {
                h.press(s, true);
            }
            h.move_to(last);
        }
        h.shot("p6b/15-radial-count-drag");
        h.press(last, false);
        h.steps(2);
    }
    let ar2 = array_of(h, c);
    bad(&mut log, ar2.count != ar.count, &format!("the first copy turned: {} → {}", ar.count, ar2.count));
    log.note(h, &format!("the first copy's square turned towards the source: {} → {} copies", ar.count, ar2.count), c, Some(true), "16-radial-count");
    if let (Some(s), Some(cs)) = (grip(h, Grip::Angle), Some(pt_screen(h, ctr))) {
        let v = s - cs;
        let rot = |v: egui::Vec2, t: f32| egui::vec2(v.x * t.cos() - v.y * t.sin(), v.x * t.sin() + v.y * t.cos());
        h.press(s, true);
        let mut last = s;
        for i in 1..=16 {
            last = cs + rot(v, 1.6 * i as f32 / 16.0);
            h.move_to(last);
        }
        h.shot("p6b/17-radial-angle-drag");
        h.press(last, false);
        h.steps(2);
    }
    let ar3 = array_of(h, c);
    bad(&mut log, (ar3.angle - ar2.angle).abs() > 10.0, &format!("the arc's arrow turned: {:.0}° → {:.0}°", ar2.angle, ar3.angle));
    log.note(h, &format!("the arc's arrow turned back: {:.0}° → {:.0}° ({} copies)", ar2.angle, ar3.angle, ar3.count), c, Some(true), "18-radial-angle");
    if let Some(s) = grip(h, Grip::Centre) {
        h.drag(s, s + egui::vec2(-50.0, 0.0), 10, true);
        h.steps(2);
    }
    let ar4 = array_of(h, c);
    let moved = (DVec3::from_array(ar4.centre) - DVec3::from_array(ar3.centre)).length();
    bad(&mut log, moved > 1.0, &format!("the centre's dot dragged: moved {moved:.2} mm"));
    log.note(h, &format!("the centre's dot dragged 50 points left: moved {moved:.2} mm"), c, Some(true), "19-radial-centre");

    // 6. Closed (Enter, a click on nothing), then opened again from its
    // step in the Sub Outliner
    h.key(Key::Enter);
    h.click(pos2(1300.0, 820.0));
    h.steps(3);
    let closed = h.st.fpoly.as_ref().unwrap().open_array().is_none();
    bad(&mut log, closed, "the Array stayed open after a click on nothing");
    let i = h.st.fpoly.as_ref().unwrap().scene.get(c).map(|o| o.steps().iter().position(|s| matches!(s, forme_poly::scene::Step::Edit(k) if matches!(o.edits[*k].op, EditOp::Array(_))))).flatten();
    if let Some(i) = i {
        h.st.select_item(nurbs_app::common::Item::Step(c, i));
        h.steps(3);
    }
    let again = h.st.fpoly.as_ref().unwrap().open_array().is_some();
    bad(&mut log, again, "the Sub Outliner's Array step did not open it again");
    log.note(h, &format!("closed by a click on nothing ({closed}), its step clicked in the Sub Outliner: open again ({again})"), c, Some(true), "20-reopened");

    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/p6b.txt", h.out), text);
    eprintln!("p6b: {} problem line(s)", log.bad);
}

fn o_steps_len(p: &nurbs_app::fpoly::AppState, obj: u32) -> usize {
    p.scene.get(obj).map(|o| o.steps().len()).unwrap_or(0)
}

fn poly_tools(h: &mut Harness) {
    use egui::Key;
    h.reset(Doc::default(), "Poly tools");
    h.key(Key::F3);
    h.steps(3);
    let mut log = PtLog { lines: Vec::new(), bad: 0, dir: "ptools" };
    let (x, y, z) = (DVec3::X, DVec3::Y, DVec3::Z);

    // 1. Extrude (Ctrl + E) on the top face, then the middle button
    let o = pt_cube(h, 0.0);
    h.key(Key::Num4);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    pt_keys(h, Modifiers::CTRL, Key::E);
    log.note(h, "Ctrl + E on the top face", o, Some(true), "01-extrude");
    pt_mid(h, 80.0, false);
    log.note(h, "middle drag right 80", o, Some(true), "02-extrude-mid");

    // 2. Shift + drag on the gizmo's Y arrow: extruded, the copy moved up
    let o = pt_cube(h, 60.0);
    h.key(Key::Num4);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    let n0 = pt_obj(h, o).faces.len();
    pt_gizmo_shift(h, 1, 60.0);
    log.note(h, &format!("Shift + drag on the gizmo's Y arrow (faces {n0} → {})", pt_obj(h, o).faces.len()), o, Some(true), "03-gizmo-extrude");
    // and on its X arrow with a side face: the copy goes along X
    let m = pt_obj(h, o);
    h.key(Key::Num4);
    pt_click_face(h, o, pt_face(&m, x), false);
    pt_gizmo_shift(h, 0, 50.0);
    log.note(h, "Shift + drag on the gizmo's X arrow, the +X face", o, Some(true), "04-gizmo-extrude-x");

    // 2b. 3ds Max's Smart Extrude (Romain 18 Dec.): an inset face pushed
    // in by Shift + the Y arrow (along its normal, a closed part) cuts a
    // pocket; pushed further, a hole through
    for (x, px, what, shot) in [(-80.0, -30.0, "a pocket", "04b-smart-pocket"), (-140.0, -260.0, "through: a hole", "04c-smart-hole")] {
        let o = pt_cube(h, x);
        h.key(Key::Num4);
        let m = pt_obj(h, o);
        pt_click_face(h, o, pt_face(&m, y), false);
        h.key(Key::I);
        h.steps(2);
        let v0 = pt_obj(h, o).volume();
        pt_gizmo_shift(h, 1, px);
        let m = pt_obj(h, o);
        log.note(h, &format!("Smart Extrude, the inset top pushed in by Shift + the Y arrow, {what} (volume {:.1} → {:.1})", v0, m.volume()), o, Some(true), shot);
    }

    // 3. Quick edge extrude, Ctrl + E on edges, Fill Hole
    let o = pt_cube(h, 120.0);
    h.key(Key::Num4);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    h.key(Key::Delete);
    log.note(h, "the top face deleted", o, Some(false), "05-top-deleted");
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let front_top = pt_edge(&m, DVec3::new((lo.x + hi.x) * 0.5, hi.y, hi.z));
    pt_click_edge(h, o, front_top, false);
    pt_keys(h, Modifiers::CTRL, Key::E);
    log.note(h, "Ctrl + E on the front top border edge", o, Some(false), "06-edge-extrude");
    pt_mid(h, 60.0, false);
    log.note(h, "middle drag right 60", o, Some(false), "07-edge-extrude-mid");
    // Shift + drag on the picked (new) edge, off the gizmo
    let m = pt_obj(h, o);
    let e = h.st.fpoly.as_ref().unwrap().sel_edges.first().copied();
    if let Some(e) = e {
        let mid = (m.pos[e.0 as usize] + m.pos[e.1 as usize]) * 0.5;
        let a = pt_screen(h, mid);
        let b = pt_screen(h, mid + DVec3::new(0.0, 8.0, 0.0));
        h.hold(Modifiers::SHIFT);
        h.drag(a, a + (b - a), 12, true);
        h.hold(Modifiers::NONE);
        log.note(h, "Shift + drag on the picked border edge (quick edge extrude)", o, Some(false), "08-quick-edge");
    }
    // Shift + drag on the gizmo's Y arrow with the border edge picked
    // (the camera lower: the arrow clear of the top bar)
    let m = pt_obj(h, o);
    if let Some((lo, hi)) = m.bounds() {
        pt_look(h, DVec3::new((lo.x + hi.x) * 0.5, hi.y + 25.0, (lo.z + hi.z) * 0.5).as_vec3(), 190.0, 0.6, 0.25);
    }
    pt_gizmo_shift(h, 1, 50.0);
    log.note(h, "Shift + drag on the gizmo's Y arrow, the border edge picked", o, Some(false), "09-gizmo-edge");
    // an inner edge: refused, said so
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let inner = pt_edge(&m, DVec3::new(hi.x.min(130.0), lo.y + 10.0, 10.0));
    let _ = inner;
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    if let Some((lo, hi)) = m.bounds() {
        pt_look(h, ((lo + hi) * 0.5).as_vec3(), 150.0, 0.6, 0.5);
    }
    let bottom_front = pt_edge(&m, DVec3::new(120.0, 0.0, 10.0));
    pt_click_edge(h, o, bottom_front, false);
    pt_keys(h, Modifiers::CTRL, Key::E);
    log.note(h, "Ctrl + E on an inner edge (refused)", o, Some(false), "10-inner-edge");
    let _ = (lo, hi);
    // Fill Hole: the border closed
    h.key(Key::Num3);
    pt_keys(h, Modifiers::SHIFT, Key::A);
    log.note(h, "Shift + A (Fill Hole)", o, Some(true), "11-fill-hole");

    // 4. Connect an edge ring (Shift + C), segments and slide
    let o = pt_cube(h, 180.0);
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    // the front face's two upright edges and the right face's back one: a ring of three
    let e1 = pt_edge(&m, DVec3::new(lo.x, c.y, hi.z));
    let e2 = pt_edge(&m, DVec3::new(hi.x, c.y, hi.z));
    let e3 = pt_edge(&m, DVec3::new(hi.x, c.y, lo.z));
    pt_click_edge(h, o, e1, false);
    pt_click_edge(h, o, e2, true);
    pt_click_edge(h, o, e3, true);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    log.note(h, "Shift + C on three upright edges (a ring over two faces)", o, Some(true), "12-connect");
    pt_mid(h, 48.0, true);
    log.note(h, "Shift + middle drag (segments)", o, Some(true), "13-connect-segs");
    pt_mid(h, -60.0, false);
    log.note(h, "middle drag left (no slide since 6 Dec.: nothing changes)", o, Some(true), "14-connect-slide");
    // the card's sliders: the same operation
    h.st.settings.show_scopes = true;
    h.steps(2);
    h.shot("ptools/14b-connect-card");
    h.st.settings.show_scopes = false;
    // Connect on a face: a cross
    h.key(Key::Num4);
    let m = pt_obj(h, o);
    pt_click_face(h, o, pt_face(&m, y), false);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    log.note(h, "Shift + C on the top face (a cross)", o, Some(true), "15-connect-face");
    // Connect two points: a fresh cube's right face, its diagonal
    let o = pt_cube(h, -60.0);
    h.key(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    let rf = pt_face(&m, x);
    let l = m.faces[rf].loops[0].clone();
    let corners: Vec<u32> = l.iter().copied().filter(|&v| {
        let p = m.pos[v as usize];
        (p.y - lo.y).abs() < 1e-6 || (p.y - hi.y).abs() < 1e-6
    }).filter(|&v| {
        let p = m.pos[v as usize];
        (p.z - lo.z).abs() < 1e-6 || (p.z - hi.z).abs() < 1e-6
    }).collect();
    let pick = corners.iter().copied().find(|&v| m.pos[v as usize].y > c.y && m.pos[v as usize].z < c.z);
    let pick2 = corners.iter().copied().find(|&v| m.pos[v as usize].y < c.y && m.pos[v as usize].z > c.z);
    if let (Some(a), Some(b)) = (pick, pick2) {
        pt_click_vert(h, o, a, false);
        pt_click_vert(h, o, b, true);
        pt_keys(h, Modifiers::SHIFT, Key::C);
        log.note(h, "Shift + C on two points of a face", o, Some(true), "16-connect-points");
    }

    // 5. Merge (Shift + M): an edge's two points, the threshold lowered,
    // then an edge by piece in Edge mode
    let o = pt_cube(h, 240.0);
    h.key(Key::Num2);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let ft = pt_edge(&m, DVec3::new((lo.x + hi.x) * 0.5, hi.y, hi.z));
    pt_click_vert(h, o, ft.0, false);
    pt_click_vert(h, o, ft.1, true);
    pt_keys(h, Modifiers::SHIFT, Key::M);
    log.note(h, "Shift + M on the front top edge's two points", o, Some(true), "17-merge");
    pt_mid(h, -200.0, false);
    log.note(h, "middle drag left (the threshold under their distance: nothing merged)", o, Some(true), "18-merge-threshold");
    pt_keys(h, Modifiers::CTRL, Key::Z);
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    let rt = pt_edge(&m, DVec3::new(hi.x, hi.y, (lo.z + hi.z) * 0.5));
    pt_click_edge(h, o, rt, false);
    pt_keys(h, Modifiers::SHIFT, Key::M);
    log.note(h, "Shift + M on the right top edge (Edge mode)", o, Some(true), "19-merge-edge");

    // 6. Bridge (Shift + B): an arch. The top cut in three along X
    // (Connect, 2 segments), the two outer strips extruded up, their facing
    // walls bridged, then divisions
    let o = pt_cube(h, 300.0);
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    let tf = pt_edge(&m, DVec3::new(c.x, hi.y, hi.z));
    let tb = pt_edge(&m, DVec3::new(c.x, hi.y, lo.z));
    pt_click_edge(h, o, tf, false);
    pt_click_edge(h, o, tb, true);
    pt_keys(h, Modifiers::SHIFT, Key::C);
    pt_mid(h, 24.0, true);
    log.note(h, "Shift + C on the top's front and back edges, 2 segments", o, Some(true), "20-arch-connect");
    h.key(Key::Num4);
    let m = pt_obj(h, o);
    let tops: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.9).collect();
    let left = tops.iter().copied().min_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
    let right = tops.iter().copied().max_by(|&a, &b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
    pt_click_face(h, o, left, false);
    pt_click_face(h, o, right, true);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 120.0, false);
    // a second storey: its facing walls are bridged (the first storey's
    // would lie on the middle strip, a face already there)
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 80.0, false);
    log.note(h, "the two outer strips extruded twice (Ctrl + E, middle drag)", o, Some(true), "21-arch-posts");
    let m = pt_obj(h, o);
    let inner: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).x.abs() > 0.9 && m.face_centre(f).y > hi.y + 0.1 && (m.face_centre(f).x - c.x).abs() < (hi.x - lo.x) * 0.3).collect();
    let top_y = inner.iter().map(|&f| m.face_centre(f).y).fold(f64::MIN, f64::max);
    let walls: Vec<usize> = inner.into_iter().filter(|&f| m.face_centre(f).y > top_y - 0.1).collect();
    eprintln!("ptools: facing walls {}", walls.len());
    if walls.len() == 2 {
        let a = pt_click_face(h, o, walls[0], false);
        let b = pt_click_face(h, o, walls[1], true);
        if !(a && b) {
            // the far wall hidden by the near post: picked by code (said)
            let ids: Vec<u32> = walls.iter().map(|&f| m.faces[f].id).collect();
            h.st.fpoly.as_mut().unwrap().sel_faces = ids;
            eprintln!("ptools: the facing walls picked by code (one hides the other)");
        }
        pt_keys(h, Modifiers::SHIFT, Key::B);
        log.note(h, "Shift + B on the two facing walls (an arch)", o, Some(true), "22-bridge");
        pt_mid(h, 72.0, false);
        log.note(h, "middle drag right (divisions)", o, Some(true), "23-bridge-div");
    }
    // Bridge between border edges: two holes' rims facing each other
    let o = pt_cube(h, 360.0);
    h.key(Key::Num4);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let top = pt_face(&m, y);
    pt_click_face(h, o, top, false);
    h.key(Key::I);
    pt_keys(h, Modifiers::CTRL, Key::E);
    pt_mid(h, 80.0, false);
    let _ = (lo, hi, z);
    log.note(h, "a post: the top inset and extruded", o, Some(true), "24-post");

    // 7. Multi-Cut (S): a cut across the front face, then Enter
    let o = pt_cube(h, 420.0);
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    h.key(Key::S);
    h.steps(1);
    let a = pt_screen(h, DVec3::new(lo.x, c.y + 3.0, hi.z));
    let b = pt_screen(h, DVec3::new(hi.x, c.y - 3.0, hi.z));
    h.click(a);
    h.click(b);
    h.key(Key::Enter);
    log.note(h, "S, two clicks across the front face, Enter", o, Some(true), "25-knife");

    // 8. Bevel (B and Ctrl + B) on the front top edge
    let o = pt_cube(h, 480.0);
    h.key(Key::Num3);
    let m = pt_obj(h, o);
    let (lo, hi) = m.bounds().unwrap();
    let ft = pt_edge(&m, DVec3::new((lo.x + hi.x) * 0.5, hi.y, hi.z));
    pt_click_edge(h, o, ft, false);
    pt_keys(h, Modifiers::CTRL, Key::B);
    pt_mid(h, 40.0, false);
    h.key(Key::Enter);
    log.note(h, "Ctrl + B on the front top edge, middle drag", o, Some(true), "26-bevel");

    // the whole scene
    pt_look(h, Vec3::new(240.0, 15.0, 0.0), 560.0, 0.35, 0.45);
    h.key(Key::Num1);
    h.steps(3);
    h.shot("ptools/27-all");
    let text = format!("{} problem line(s)\n{}\n", log.bad, log.lines.join("\n"));
    let _ = std::fs::write(format!("{}/ptools.txt", h.out), text);
    eprintln!("ptools: {} problem line(s)", log.bad);
}


/// The SDF tab's 7 Dec. 22 h 51 list (Romain): Vertex / Edge / Face modes
/// as Poly's (1 2 3, Maya's combos, conversion, marking menus), XSI's red,
/// the bevel dragged straight on an edge, the white centre of R, the
/// transparency, the raymarcher's edges, a shape dragged from one SDF
/// object to another in the Sub Outliner, the eye, the outliner's bottom.
/// The SDF Cube's Knife and Extrude (7 Dec., night: "sur le cube… un Knife
/// et Extrude tool comme ceux de Poly"), by keys and pointer: K, loops
/// across three edges, regions of the top picked, Ctrl + E, the arrow up,
/// Ctrl + E again from its end, a pocket in the front, raymarched, undo.
fn sdf_knife(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    h.reset(Doc::default(), "SDF Knife");
    h.key(Key::F4);
    h.steps(3);
    h.key(Key::B);
    h.st.sdf_settle();
    h.steps(2);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(16.0, 10.0, 12.0);
        }
    });
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 2.2;
    // the Cube lower on screen, clear of the docked window (its extrusion's
    // arrow sat under it, so the drag moved nothing)
    h.st.camera.target += Vec3::Y * h.st.camera.dist * 0.12;
    h.steps(3);
    let world = |h: &Harness, v: Vec3| {
        let (_, _, _, m) = h.st.sdf_cube().unwrap();
        m.transform_point3(v)
    };
    let handle = |h: &Harness, k: Handle| h.st.sdf_part_handles().into_iter().find(|x| x.0 == k).map(|x| (x.1.as_vec3(), x.2.as_vec3()));
    let log = |h: &Harness, what: &str| {
        let c = h.st.sdf_cube().and_then(|c| c.2.cage);
        eprintln!("{what}: loops {:?} cells {:?} faces {:?} extrude {:?} toast {:?}", c.map(|c| [c.cuts.along(0), c.cuts.along(1), c.cuts.along(2)]), h.st.sdf_cells, h.st.sdf_faces, h.st.sdf_extrude.as_ref().map(|x| (x.parts.len(), x.depth)), h.st.toast.as_ref().map(|t| t.text.clone()));
    };
    h.key_now(Key::Num3);
    h.steps(2);
    // K: across the top front edge at 3/10, the right front edge in its
    // middle, the top right edge in its middle
    h.key_now(Key::K);
    h.steps(2);
    let p = h.screen_of(world(h, Vec3::new(-6.4, 10.0, 12.0)));
    h.move_to(p);
    h.steps(2);
    h.shot("sdf-knife-01-hover");
    h.click(p);
    for v in [Vec3::new(16.0, 0.0, 12.0), Vec3::new(16.0, 10.0, 0.0)] {
        let p = h.screen_of(world(h, v));
        h.move_to(p);
        h.steps(1);
        h.click(p);
    }
    h.st.sdf_settle();
    h.steps(2);
    log(h, "three loops");
    h.shot("sdf-knife-02-loops");
    h.key_now(Key::Escape);
    h.steps(2);
    // the top's two +X regions, the second with Shift: one block
    h.click(h.screen_of(world(h, Vec3::new(4.0, 10.0, 6.0))));
    h.hold(Modifiers::SHIFT);
    h.click(h.screen_of(world(h, Vec3::new(4.0, 10.0, -6.0))));
    h.hold(Modifiers::NONE);
    h.steps(2);
    log(h, "regions picked");
    h.shot("sdf-knife-03-regions");
    h.hold(Modifiers::CTRL);
    h.key_now(Key::E);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(2);
    log(h, "extruded");
    h.shot("sdf-knife-04-extruded");
    if let Some((a0, b0)) = handle(h, Handle::SdfExtrude) {
        let g = a0 + (b0 - a0) * 0.7;
        h.drag(h.screen_of(g), h.screen_of(g + Vec3::Y * 4.0), 10, false);
        h.steps(1);
        h.shot("sdf-knife-05-arrow-live");
        h.press(h.screen_of(g + Vec3::Y * 4.0), false);
        h.st.sdf_settle();
        h.steps(2);
    }
    log(h, "arrow dragged");
    // again: from its end, narrower step
    h.hold(Modifiers::CTRL);
    h.key_now(Key::E);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(2);
    log(h, "again");
    h.shot("sdf-knife-06-again");
    h.key_now(Key::Escape);
    h.steps(1);
    // the front's lower right region pushed in: a pocket
    h.click(h.screen_of(world(h, Vec3::new(8.0, -5.0, 12.0))));
    h.steps(1);
    h.hold(Modifiers::CTRL);
    h.key_now(Key::E);
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(2);
    if let Some((a0, b0)) = handle(h, Handle::SdfExtrude) {
        let g = a0 + (b0 - a0) * 0.7;
        h.drag(h.screen_of(g), h.screen_of(g - Vec3::Z * 9.0), 12, true);
        h.st.sdf_settle();
        h.steps(2);
    }
    log(h, "pocket");
    h.shot("sdf-knife-07-pocket");
    h.key_now(Key::Escape);
    h.st.settings.sdf_raymarch = true;
    h.steps(3);
    h.shot("sdf-knife-08-ray");
    h.st.camera.yaw -= 0.35;
    h.st.camera.pitch = (h.st.camera.pitch - 0.15).max(0.1);
    h.st.camera.dist *= 0.7;
    h.steps(3);
    h.shot("sdf-knife-09-ray-turned");
    h.st.settings.sdf_raymarch = false;
    // the shapes in the Sub Outliner, then undo the pocket and its depth
    h.key_now(Key::Num4);
    h.steps(3);
    h.shot("sdf-knife-10-object");
    // Ctrl + Z goes back through the selections too: until the pocket goes
    let id = h.st.selection.first().copied();
    let count = |h: &Harness| id.and_then(|id| h.st.doc.feature(id)).and_then(nurbs_app::sdf::scene_of).map(|s| nurbs_app::sdf::shapes(s).len()).unwrap_or(0);
    let n0 = count(h);
    h.hold(Modifiers::CTRL);
    for _ in 0..6 {
        if count(h) < n0 {
            break;
        }
        h.key_now(Key::Z);
    }
    h.hold(Modifiers::NONE);
    h.st.sdf_settle();
    h.steps(3);
    eprintln!("after the undos: {} shapes", id.and_then(|id| h.st.doc.feature(id)).and_then(nurbs_app::sdf::scene_of).map(|s| nurbs_app::sdf::shapes(s).len()).unwrap_or(0));
    h.shot("sdf-knife-11-undone");
}

fn sdf_7dec(h: &mut Harness) {
    use egui::{Key, Modifiers};
    use nurbs_app::state::Handle;
    let shapes_of = |h: &Harness, id: u32| h.st.doc.feature(id).and_then(nurbs_app::sdf::scene_of).map(|s| nurbs_app::sdf::shapes(s).len()).unwrap_or(0);
    h.reset(Doc::default(), "SDF 7 Dec");
    h.key(Key::F4);
    h.steps(3);
    h.key(Key::B);
    h.st.sdf_settle();
    h.steps(2);
    h.st.sdf_edit_node("Size", |n| {
        if let Some(s) = n.shape_mut() {
            s.size = Vec3::new(16.0, 10.0, 12.0);
        }
    });
    h.st.sdf_settle();
    h.st.frame_current();
    h.settle();
    h.st.camera.dist *= 2.0;
    h.steps(3);
    let a = h.st.selection[0];
    let world = |h: &Harness, v: Vec3| {
        let (_, _, _, m) = h.st.sdf_cube().unwrap();
        m.transform_point3(v)
    };
    let handle = |h: &Harness, k: Handle| h.st.sdf_part_handles().into_iter().find(|x| x.0 == k).map(|x| (x.1.as_vec3(), x.2.as_vec3()));
    // 1: the corners
    h.key_now(Key::Num1);
    h.steps(2);
    h.shot("sdf7-01-vertex");
    let c = h.screen_of(world(h, Vec3::new(16.0, 10.0, 12.0)));
    h.click(c);
    h.steps(2);
    eprintln!("corner picked: {:?}", h.st.sdf_verts);
    h.shot("sdf7-02-corner");
    if let Some((a0, b0)) = handle(h, Handle::SdfCorner(0)) {
        let g = a0 + (b0 - a0) * 0.7;
        h.drag(h.screen_of(g), h.screen_of(g + Vec3::X * 4.0), 10, true);
        h.st.sdf_settle();
        h.steps(2);
        eprintln!("cage after corner +X: {:?}", h.st.sdf_cube().and_then(|c| c.2.cage));
        h.shot("sdf7-03-corner-moved");
    }
    // 3: two faces, the second with Shift (Maya: toggle)
    h.key_now(Key::Num3);
    h.steps(2);
    h.click(h.screen_of(world(h, Vec3::new(4.0, 10.0, 3.0))));
    h.hold(Modifiers::SHIFT);
    h.click(h.screen_of(world(h, Vec3::new(4.0, -3.0, 12.0))));
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("faces picked: {:?}", h.st.sdf_faces);
    h.shot("sdf7-04-two-faces");
    // Ctrl + 2: converted to their edges
    h.hold(Modifiers::CTRL);
    h.key_now(Key::Num2);
    h.hold(Modifiers::NONE);
    h.steps(2);
    eprintln!("converted to edges: {:?} mode {:?}", h.st.sdf_edges, h.st.sel_mode);
    h.shot("sdf7-05-to-edges");
    // the marking menus: alone, Shift, Ctrl
    let on = h.screen_of(world(h, Vec3::new(4.0, 2.0, 12.0)));
    for (m, name) in [(Modifiers::NONE, "sdf7-06-menu"), (Modifiers::SHIFT, "sdf7-07-menu-shift"), (Modifiers::CTRL, "sdf7-08-menu-ctrl")] {
        h.hold(m);
        h.rpress(on, true);
        h.steps(15);
        h.move_to(on + vec2(0.0, -70.0));
        h.steps(2);
        eprintln!("menu {name}: open {} ctx {:?}", h.st.marking.is_open(), h.st.marking.menu.as_ref().map(|m| m.ctx));
        h.shot(name);
        h.move_to(on);
        h.steps(2);
        h.rpress(on, false);
        h.hold(Modifiers::NONE);
        h.steps(2);
    }
    // Edge mode, nothing picked: a press on an edge and a drag = its bevel
    h.st.sdf_edges.clear();
    h.steps(1);
    let (_, _, sh, m) = h.st.sdf_cube().unwrap();
    let pl = nurbs_app::sdf_cage::planes_of(&sh);
    let e = forme_core::cage::edge_between(2, 4).unwrap_or(0);
    let [ea, eb] = forme_core::cage::edge_ends(&pl, e).unwrap();
    let em = m.transform_point3((ea + eb) * 0.5);
    let inward = m.transform_vector3(forme_core::cage::edge_inward(&pl, e)).normalize();
    let (pa, pt) = (h.screen_of(em), h.screen_of(em + inward * 3.0));
    h.drag(pa, pt, 10, false);
    h.steps(1);
    h.shot("sdf7-09-direct-bevel-live");
    h.press(pt, false);
    h.st.sdf_settle();
    h.steps(2);
    eprintln!("direct bevel: edge {e} {:?}", h.st.sdf_cube().map(|c| c.2.edge_radius(e)));
    h.shot("sdf7-10-direct-bevel");
    // 4, R: the white centre scales all three ways
    h.key_now(Key::Num4);
    h.key_now(Key::R);
    h.steps(2);
    let before = h.st.sdf_cube().map(|c| c.2.size);
    if let Some(p) = h.st.sdf_pivot() {
        let c = h.screen_of(p.as_vec3());
        h.drag(c, c + egui::vec2(60.0, 0.0), 10, true);
        h.st.sdf_settle();
        h.steps(2);
    }
    eprintln!("scale all: {:?} → {:?}", before, h.st.sdf_cube().map(|c| c.2.size));
    h.shot("sdf7-11-scale-all");
    h.key_now(Key::W);
    // the object's ball see-through: mesh, then raymarched
    let mat = h.st.doc.feature(a).map(|f| f.material).unwrap_or(0);
    h.st.edit_look(mat, "Transparency", |l| l.transparency = 0.55);
    h.st.end_look();
    h.steps(3);
    h.shot("sdf7-12-glass-mesh");
    h.st.settings.sdf_raymarch = true;
    h.steps(3);
    h.shot("sdf7-13-glass-ray");
    h.st.edit_look(mat, "Transparency", |l| l.transparency = 0.0);
    h.st.end_look();
    h.st.selection.clear();
    h.st.sdf_sel = None;
    h.steps(3);
    h.shot("sdf7-14-ray-edges");
    h.st.settings.sdf_raymarch = false;
    h.steps(3);
    h.shot("sdf7-14b-mesh-edges");
    h.st.selection = vec![a];
    h.st.settings.sdf_raymarch = false;
    // a second object (a cylinder and a sphere), beside the first
    h.st.selection.clear();
    h.st.sdf_sel = None;
    h.steps(1);
    h.key(Key::C);
    h.st.sdf_settle();
    let b = h.st.selection[0];
    h.st.edit("Place", |d| {
        if let Some(f) = d.feature_mut(b) {
            f.origin += glam::DVec3::new(46.0, 0.0, 0.0);
        }
    });
    h.key(Key::O);
    h.st.sdf_settle();
    h.st.frame_all();
    h.settle();
    h.st.selection = vec![b];
    h.st.sdf_sel = None;
    h.st.outline_focus = Some(b);
    h.steps(4);
    eprintln!("A {} shapes, B {} shapes", shapes_of(h, a), shapes_of(h, b));
    h.shot("sdf7-15-two-objects");
    // the sphere's row in the Sub Outliner dragged onto A's row
    let items = h.st.element_items(b);
    let rect_of = |h: &Harness, it: nurbs_app::common::Item| h.ctx.data(|d| d.get_temp::<egui::Rect>(egui::Id::new(("item-rect", it))));
    let row_of = |h: &Harness, id: u32| h.ctx.data(|d| d.get_temp::<(egui::Rect, u64)>(egui::Id::new(("row-rect", id))).map(|(r, _)| r));
    let drag_rows = |h: &mut Harness, from: Pos2, to: Pos2, shot: &str| {
        h.press(from, true);
        for i in 1..=12 {
            h.move_to(from + (to - from) * (i as f32 / 12.0));
        }
        h.steps(1);
        h.shot(shot);
        h.press(to, false);
        h.st.sdf_settle();
        h.steps(3);
    };
    if let (Some(it), Some(to)) = (items.last().copied(), row_of(h, a)) {
        match rect_of(h, it) {
            Some(fr) => drag_rows(h, fr.center(), to.center(), "sdf7-16-drag-live"),
            None => eprintln!("!! the sphere's row is not drawn"),
        }
    }
    eprintln!("after the drag: A {} shapes, B {} shapes", shapes_of(h, a), shapes_of(h, b));
    h.shot("sdf7-17-moved");
    // B's last shape too: B goes
    h.st.selection = vec![b];
    h.st.sdf_sel = None;
    h.st.outline_focus = Some(b);
    h.steps(3);
    let items = h.st.element_items(b);
    if let (Some(it), Some(to)) = (items.first().copied(), row_of(h, a)) {
        if let Some(fr) = rect_of(h, it) {
            drag_rows(h, fr.center(), to.center(), "sdf7-18-drag-last");
        }
    }
    eprintln!("after the last: A {} shapes, B there {}", shapes_of(h, a), h.st.doc.feature(b).is_some());
    h.shot("sdf7-19-b-gone");
    // the eye on A's row: hidden, then shown again (mesh and raymarched)
    for ray in [false, true] {
        h.st.settings.sdf_raymarch = ray;
        h.steps(2);
        if let Some(r) = row_of(h, a) {
            let eye = Pos2::new(r.max.x - 18.0, r.center().y);
            h.click(eye);
            h.steps(3);
            eprintln!("eye (ray {ray}): visible {:?}, shown meshes {}", h.st.doc.feature(a).map(|f| f.visible), h.st.shown_meshes().len());
            h.shot(if ray { "sdf7-21-hidden-ray" } else { "sdf7-20-hidden" });
            h.click(eye);
            h.steps(3);
        }
    }
    h.st.settings.sdf_raymarch = false;
    // many objects: the outliner's last row in sight
    for i in 0..9 {
        h.st.selection.clear();
        h.st.sdf_sel = None;
        h.key(if i % 2 == 0 { Key::O } else { Key::B });
        h.st.sdf_settle();
    }
    h.st.selection.clear();
    h.steps(4);
    h.shot("sdf7-22-outliner-bottom");
}

/// `sdf-car`: an SDF asset read from a JSON file (`FORME_CAR`: `objects`,
/// each its `name`, `material` and forme_core `scene`; `looks`, the balls'
/// colours), saved as a document (`FORME_SAVE`), then raymarched without
/// the interface from the views of `FORME_CAR_VIEWS`
/// ("name:tx,ty,tz,dist,yaw,pitch[,fov];…", at `FORME_CAR_SIZE` "w,h"
/// pixels, 1:1) and once with the interface (`sdf-car/ui`). Made to model
/// the front of Romain's police car (14 Dec.) against his picture.
fn sdf_car(h: &mut Harness) {
    let Ok(path) = std::env::var("FORME_CAR") else {
        eprintln!("sdf-car: set FORME_CAR to the asset's JSON file");
        return;
    };
    let t0 = Instant::now();
    let v: serde_json::Value = match std::fs::read_to_string(&path).map_err(|e| e.to_string()).and_then(|s| serde_json::from_str(&s).map_err(|e| e.to_string())) {
        Ok(v) => v,
        Err(e) => {
            eprintln!("sdf-car: {path}: {e}");
            return;
        }
    };
    let mut d = Doc::default();
    let mut shapes = 0;
    for o in v["objects"].as_array().cloned().unwrap_or_default() {
        let name = o["name"].as_str().unwrap_or("SDF").to_string();
        let scene: forme_core::Scene = match serde_json::from_value(o["scene"].clone()) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("sdf-car: {name}: {e}");
                return;
            }
        };
        shapes += scene.nodes.len().saturating_sub(1);
        let fid = d.add_mesh(nurbs_kernel::mesh::MeshKind::Sdf, &[], vec![], DVec3::ZERO, DQuat::IDENTITY, &name);
        let f = d.feature_mut(fid).unwrap();
        f.material = o["material"].as_u64().unwrap_or(0) as u32;
        if let Some(m) = f.mesh.as_mut() {
            let mut model = nurbs_kernel::mesh::SdfModel::new();
            model.scene = scene;
            m.make_mut().sdf = Some(model);
        }
    }
    for l in v["looks"].as_array().cloned().unwrap_or_default() {
        let c: Vec<f32> = l["color"].as_array().map(|a| a.iter().filter_map(|x| x.as_f64()).map(|x| x as f32).collect()).unwrap_or_default();
        if c.len() == 3 {
            nurbs_app::materials::set_look(&mut d, l["material"].as_u64().unwrap_or(0) as u32, [c[0], c[1], c[2]], l["specular"].as_f64().unwrap_or(0.5) as f32, 0.0);
        }
    }
    h.reset(d, "Police car");
    h.key(egui::Key::F4);
    h.st.settings.sdf_raymarch = true;
    h.st.settings.sdf_ray_scale = 1;
    h.st.settings.grid = std::env::var("FORME_CAR_GRID").is_ok();
    h.st.sdf_settle();
    h.st.frame_all();
    h.settle();
    h.st.sdf_settle();
    h.steps(3);
    eprintln!("sdf-car: {} objects, {shapes} shapes, opened and meshed in {:.0} ms", h.st.doc.features.len(), t0.elapsed().as_secs_f64() * 1e3);
    if let Ok(p) = std::env::var("FORME_SAVE") {
        // the app's own format, read back as the app opens it
        std::fs::write(&p, h.st.doc.to_json()).ok();
        let back = std::fs::read_to_string(&p).map_err(|e| e.to_string()).and_then(|s| Doc::from_json(&s));
        match back {
            Ok(d) => eprintln!("sdf-car: saved {p}, read back: {} features", d.features.len()),
            Err(e) => eprintln!("sdf-car: saved {p}, NOT read back: {e}"),
        }
    }
    car_views(h, "sdf-car");
}

/// `nurbs-car`: a document of the Forme tab (`FORME_DOC`, a .fnurbs made
/// by a script) opened and built by the kernel, its errors printed, saved
/// as the app has it (`FORME_SAVE`), its edges written with their faces'
/// tags (`FORME_CAR_DUMP`, to name an edge in a fillet), then the views of
/// `sdf-car` (`FORME_CAR_VIEWS`, `FORME_CAR_SIZE`, `FORME_CAR_UI`). Made to
/// model the front of Romain's police car in NURBS (14 Dec., 20 h 59:
/// "fait le meme exercice mais avec NURBS").
fn nurbs_car(h: &mut Harness) {
    let Ok(path) = std::env::var("FORME_DOC") else {
        eprintln!("nurbs-car: set FORME_DOC to the document (.fnurbs)");
        return;
    };
    let t0 = Instant::now();
    let mut d = match std::fs::read_to_string(&path).map_err(|e| e.to_string()).and_then(|s| Doc::from_json(&s)) {
        Ok(d) => d,
        Err(e) => {
            eprintln!("nurbs-car: {path}: {e}");
            return;
        }
    };
    d.regen_curves();
    let name = std::path::Path::new(&path).file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or("Car".into());
    h.reset(d, &name);
    // a first build may take minutes (the harness waits 20 s at a time)
    let wait: f64 = std::env::var("FORME_CAR_WAIT").ok().and_then(|v| v.parse().ok()).unwrap_or(600.0);
    while h.st.building() && t0.elapsed().as_secs_f64() < wait {
        h.settle();
    }
    h.st.settings.grid = std::env::var("FORME_CAR_GRID").is_ok();
    h.st.frame_all();
    h.settle();
    let (faces, edges, tris, ms, errors) = h.st.model.as_ref().map(|m| (m.faces.len(), m.edges.len(), m.triangles.len(), m.ms, m.errors.clone())).unwrap_or_default();
    eprintln!("nurbs-car: {} features, {} objects, {faces} faces, {edges} edges, {tris} triangles, built in {:.1} s (kernel {:.0} ms){}", h.st.doc.features.len(), h.st.doc.objects.len(), t0.elapsed().as_secs_f64(), ms, if h.st.building() { ", STILL BUILDING" } else { "" });
    for e in &errors {
        eprintln!("nurbs-car: error: {e}");
    }
    if let Ok(p) = std::env::var("FORME_CAR_DUMP") {
        // each edge: its two faces' packed tags (-1: none), its middle
        let mut out = vec![];
        if let Some(m) = h.st.model.as_ref() {
            let tag = |i: i32| if i < 0 { -1 } else { m.faces.get(i as usize).and_then(|f| f.tag).map(|t| t.pack()).unwrap_or(-1) };
            for e in m.edges.iter().filter(|e| !e.seam && !e.pts.is_empty()) {
                let q = e.pts[e.pts.len() / 2];
                out.push(serde_json::json!({ "faces": [tag(e.faces[0]), tag(e.faces[1])], "at": [q[0], q[1], q[2]], "from": e.pts[0], "to": e.pts[e.pts.len() - 1] }));
            }
        }
        std::fs::write(&p, serde_json::Value::Array(out).to_string()).ok();
    }
    if let Ok(p) = std::env::var("FORME_SAVE") {
        std::fs::write(&p, h.st.doc.to_json()).ok();
        match std::fs::read_to_string(&p).map_err(|e| e.to_string()).and_then(|s| Doc::from_json(&s)) {
            Ok(d) => eprintln!("nurbs-car: saved {p}, read back: {} features", d.features.len()),
            Err(e) => eprintln!("nurbs-car: saved {p}, NOT read back: {e}"),
        }
    }
    car_views(h, "nurbs-car");
}

/// The views of a car scenario: bare ones from `FORME_CAR_VIEWS` at
/// `FORME_CAR_SIZE`, then one with the interface (`FORME_CAR_UI`).
fn car_views(h: &mut Harness, prefix: &str) {
    // the pointer away from the part: nothing hovered
    h.move_to(pos2(2.0, 2.0));
    h.steps(2);
    let size: Vec<u32> = std::env::var("FORME_CAR_SIZE").unwrap_or("1401,653".into()).split(',').filter_map(|x| x.trim().parse().ok()).collect();
    let (w, hh) = (size.first().copied().unwrap_or(1401), size.get(1).copied().unwrap_or(653));
    let views = std::env::var("FORME_CAR_VIEWS").unwrap_or_default();
    for item in views.split(';').filter(|x| !x.trim().is_empty()) {
        let Some((name, nums)) = item.split_once(':') else { continue };
        let n: Vec<f32> = nums.split(',').filter_map(|x| x.trim().parse().ok()).collect();
        if n.len() < 6 {
            continue;
        }
        h.st.camera.target = Vec3::new(n[0], n[1], n[2]);
        h.st.camera.dist = n[3];
        h.st.camera.yaw = n[4];
        h.st.camera.pitch = n[5];
        if let Some(f) = n.get(6) {
            h.st.camera.fov_y = *f;
        }
        h.steps(2);
        let t = Instant::now();
        car_bare(h, &format!("{prefix}/{}", name.trim()), w, hh);
        eprintln!("{prefix}: {} in {:.0} ms", name.trim(), t.elapsed().as_secs_f64() * 1e3);
    }
    if let Ok(ui) = std::env::var("FORME_CAR_UI") {
        // "tx,ty,tz,dist,yaw,pitch[,fov]" for the camera, else framed on all
        let n: Vec<f32> = ui.split(',').filter_map(|s| s.trim().parse().ok()).collect();
        if n.len() >= 6 {
            h.st.camera.target = Vec3::new(n[0], n[1], n[2]);
            h.st.camera.dist = n[3];
            h.st.camera.yaw = n[4];
            h.st.camera.pitch = n[5];
            if let Some(f) = n.get(6) {
                h.st.camera.fov_y = *f;
            }
        } else {
            h.st.frame_all();
        }
        h.settle();
        h.shot(&format!("{prefix}/ui"));
    }
}

/// The 3D view alone, `w` × `hh` pixels, with the camera as it is (the
/// interface left out, as the link's captures are).
fn car_bare(h: &mut Harness, name: &str, w: u32, hh: u32) {
    let keep = (h.st.screen, h.st.view_rect);
    h.st.screen = [w as f32, hh as f32];
    h.st.view_rect = [0.0, 0.0, w as f32, hh as f32];
    let tex = h.gpu.target(w, hh);
    let view = tex.create_view(&Default::default());
    h.drawer.render(&h.gpu.device, &h.gpu.queue, &view, [w, hh], 1.0, &h.st, &[], &mut egui::TexturesDelta::default());
    let px = h.gpu.read_rgba(&tex);
    (h.st.screen, h.st.view_rect) = keep;
    let path = format!("{}/{}.png", h.out, name);
    if let Some(dir) = std::path::Path::new(&path).parent() {
        std::fs::create_dir_all(dir).ok();
    }
    image::save_buffer(&path, &px, w, hh, image::ExtendedColorType::Rgba8).expect("png");
}
