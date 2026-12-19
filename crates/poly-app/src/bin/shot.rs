//! Forme Poly's capture harness: the real app headless (egui + wgpu, a
//! software GPU is fine), driven by real pointer and key events, each step
//! logged with the meshes checked (closed, faces, time).
//!
//! forme-poly-shot OUT [scenario prefix]

use egui::{pos2, Event, Modifiers, PointerButton, Pos2, RawInput, Rect};
use forme_poly::mesh::{self, check, Mesh};
use forme_poly::Op;
use glam::DVec3;
use poly_app::draw::Drawer;
use poly_app::scene::Scene;
use poly_app::state::{Mode, Prim, Tool};
use poly_app::AppState;
use std::fmt::Write as _;

const FMT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba8UnormSrgb;

struct H {
    device: wgpu::Device,
    queue: wgpu::Queue,
    drawer: Drawer,
    ctx: egui::Context,
    st: AppState,
    t: f64,
    size: [f32; 2],
    ppp: f32,
    pending: Vec<Event>,
    mods: Modifiers,
    tex: egui::TexturesDelta,
    out: String,
    log: String,
    n: usize,
}

impl H {
    fn new(out: &str) -> H {
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor::new_without_display_handle_from_env());
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions { power_preference: wgpu::PowerPreference::HighPerformance, ..Default::default() })).expect("adapter");
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor { label: Some("shot"), required_limits: adapter.limits(), ..Default::default() })).expect("device");
        let drawer = Drawer::new(&device, FMT);
        let ctx = egui::Context::default();
        nurbs_app::theme::install(&ctx);
        std::fs::create_dir_all(out).ok();
        H { device, queue, drawer, ctx, st: AppState::new(Scene::default()), t: 0.0, size: [1600.0, 900.0], ppp: 2.0, pending: vec![], mods: Modifiers::NONE, tex: Default::default(), out: out.into(), log: String::new(), n: 0 }
    }

    fn reset(&mut self, sc: Scene) {
        self.st = AppState::new(sc);
        self.ctx = egui::Context::default();
        nurbs_app::theme::install(&self.ctx);
        self.ctx.set_zoom_factor(1.0);
        self.tex = Default::default();
        self.drawer = Drawer::new(&self.device, FMT);
        self.steps(2);
        self.st.frame_all();
        self.steps(2);
    }

    fn raw(&mut self) -> RawInput {
        let mut raw = RawInput {
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, egui::vec2(self.size[0], self.size[1]))),
            time: Some(self.t),
            predicted_dt: 1.0 / 60.0,
            events: std::mem::take(&mut self.pending),
            focused: true,
            ..Default::default()
        };
        raw.viewports.entry(egui::ViewportId::ROOT).or_default().native_pixels_per_point = Some(self.ppp);
        raw
    }

    fn step(&mut self) {
        self.t += 1.0 / 60.0;
        let raw = self.raw();
        let st = &mut self.st;
        let out = self.ctx.run_pass(raw, |ctx| poly_app::run(ctx, st));
        self.tex.append(out.textures_delta);
    }

    fn steps(&mut self, n: usize) {
        for _ in 0..n {
            self.step();
        }
    }

    fn button(&mut self, p: Pos2, b: PointerButton, down: bool) {
        self.pending.push(Event::PointerMoved(p));
        self.pending.push(Event::PointerButton { pos: p, button: b, pressed: down, modifiers: self.mods });
        self.step();
    }

    fn move_to(&mut self, p: Pos2) {
        self.pending.push(Event::PointerMoved(p));
        self.step();
    }

    fn hold(&mut self, m: Modifiers) {
        self.mods = m;
        self.pending.push(Event::ModifiersChanged(m));
        self.step();
    }

    fn key(&mut self, k: egui::Key) {
        for pressed in [true, false] {
            self.pending.push(Event::Key { key: k, physical_key: Some(k), pressed, repeat: false, modifiers: self.mods });
            self.step();
        }
    }

    /// A key as a keyboard layout sends it: what it types, where it is.
    fn key_as(&mut self, typed: egui::Key, place: egui::Key) {
        for pressed in [true, false] {
            self.pending.push(Event::Key { key: typed, physical_key: Some(place), pressed, repeat: false, modifiers: self.mods });
            self.step();
        }
    }

    fn say(&mut self, line: String) {
        eprintln!("     {line}");
        let _ = writeln!(self.log, "     {line}");
    }

    fn click(&mut self, p: Pos2) {
        self.move_to(p);
        self.button(p, PointerButton::Primary, true);
        self.button(p, PointerButton::Primary, false);
        self.steps(2);
    }

    fn drag(&mut self, b: PointerButton, a: Pos2, to: Pos2, n: usize, release: bool) {
        self.move_to(a);
        self.button(a, b, true);
        for i in 1..=n {
            let t = i as f32 / n as f32;
            self.move_to(a + (to - a) * t);
        }
        if release {
            self.button(to, b, false);
            self.step();
        }
    }

    fn scr(&self, p: DVec3) -> Pos2 {
        let s = self.st.view().project(p.as_vec3()).expect("in front");
        pos2(s[0], s[1])
    }

    fn shot(&mut self, name: &str, what: &str) {
        self.n += 1;
        self.t += 1.0 / 60.0;
        let raw = self.raw();
        let st = &mut self.st;
        let mut out = self.ctx.run_pass(raw, |ctx| poly_app::run(ctx, st));
        let paint = self.ctx.tessellate(std::mem::take(&mut out.shapes), out.pixels_per_point);
        let mut tex = std::mem::take(&mut self.tex);
        tex.append(out.textures_delta);
        let (w, h) = ((self.size[0] * self.ppp) as u32, (self.size[1] * self.ppp) as u32);
        let target = nurbs_app::remote::target(&self.device, FMT, w, h);
        let view = target.create_view(&Default::default());
        self.drawer.render(&self.device, &self.queue, &view, [w, h], out.pixels_per_point, &self.st, &paint, &mut tex);
        let px = nurbs_app::remote::read_rgba(&self.device, &self.queue, &target);
        let path = format!("{}/{:02}-{}.png", self.out, self.n, name);
        image::save_buffer(&path, &px, w, h, image::ExtendedColorType::Rgba8).expect("png");
        // every object checked
        let mut line = format!("{:02} {name}: {what}\n", self.n);
        for o in self.st.scene.objects.iter().filter(|o| o.tool_of.is_none()) {
            if let Some(e) = self.st.evals.get(&o.id) {
                let r = check(&e.mesh);
                let _ = writeln!(line, "     {}: {} faces, {} holed, closed {}, {:.1} ms{}{}", o.name, e.mesh.faces.len(), e.mesh.faces.iter().filter(|f| f.loops.len() > 1).count(), r.closed(), e.ms, if r.closed() { String::new() } else { format!(" [{r}]") }, e.error.as_ref().map(|x| format!(" ERROR {x}")).unwrap_or_default());
            }
        }
        if let Some(r) = &self.st.readout {
            let _ = writeln!(line, "     readout: {r}");
        }
        if let Some(t) = &self.st.toast {
            let _ = writeln!(line, "     toast: {}", t.text);
        }
        eprint!("{line}");
        self.log.push_str(&line);
    }

    fn mesh(&self, id: u32) -> Mesh {
        self.st.mesh_of(id).cloned().unwrap_or_default()
    }
}

fn turned_x(mut m: Mesh) -> Mesh {
    // Y up → X along (a cylinder lying down)
    for p in &mut m.pos {
        *p = DVec3::new(p.y, -p.x, p.z);
    }
    m
}

fn moved(mut m: Mesh, d: DVec3) -> Mesh {
    m.translate(d);
    m
}

/// A block, a cylinder through its top, a bar across it: Sub, live.
fn bool_scene() -> (Scene, u32, u32, u32) {
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(60.0, 30.0, 40.0));
    let cyl = s.add("Cylinder", moved(mesh::cylinder(8.0, 50.0, 40), DVec3::new(-12.0, -10.0, 0.0)));
    let bar = s.add("Cube", moved(turned_x(mesh::cube(10.0, 80.0, 10.0)), DVec3::new(-40.0, 15.0, 20.0)));
    (s, base, cyl, bar)
}

fn scenario_booleans(h: &mut H) {
    let (s, base, cyl, bar) = bool_scene();
    h.reset(s);
    h.st.camera.yaw = 0.7;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.shot("objects", "a block, a cylinder through it, a bar along its front");
    // pick the block, then the cutters (clicks with Shift), Sub from the marking menu
    let pb = h.scr(DVec3::new(20.0, 15.0, 20.0));
    h.click(pb);
    h.hold(Modifiers::SHIFT);
    let pc = h.scr(DVec3::new(-12.0, 38.0, 0.0));
    h.click(pc);
    let pr = h.scr(DVec3::new(30.0, 15.0, 20.0) + DVec3::new(0.0, 0.0, 0.0));
    let _ = pr;
    h.st.sel_objs = vec![base, cyl, bar];
    h.hold(Modifiers::NONE);
    // the marking menu: right press, towards SW (Boolean Sub), held
    let at = pos2(800.0, 450.0);
    h.drag(PointerButton::Secondary, at, at + egui::vec2(-70.0, 70.0), 6, false);
    h.steps(15);
    h.shot("marking-menu", "right drag: the marking menu, Boolean Sub under the pointer");
    h.button(at + egui::vec2(-70.0, 70.0), PointerButton::Secondary, false);
    h.steps(3);
    h.shot("sub-live", "Sub: the block cut by both, the cutters kept as wires (live)");
    // the cylinder moved by the gizmo: the hole follows
    h.st.sel_objs = vec![cyl];
    h.key(egui::Key::W);
    h.steps(2);
    let (c, ends) = h.st.gizmo_axes().expect("gizmo");
    let (a, e) = (pos2(c.x, c.y), pos2(ends[0].x, ends[0].y));
    let from = a + (e - a) * 0.8;
    h.drag(PointerButton::Primary, from, from + (e - a).normalized() * 70.0, 8, true);
    h.shot("cutter-moved", "the cylinder dragged along X: the hole follows at once");
    // Edge mode: the hole's rim bevelled with B, sized with the middle button
    h.key(egui::Key::Q);
    h.st.sel_objs = vec![base];
    h.st.active = Some(base);
    h.key(egui::Key::Num2);
    let m = h.mesh(base);
    let top = m.face_by_id(2).expect("top");
    let rim: Vec<(u32, u32)> = m.faces[top].loops[1..].iter().flat_map(|l| (0..l.len()).map(move |i| forme_poly::mesh::ekey(l[i], l[(i + 1) % l.len()]))).collect();
    h.st.sel_edges = rim.clone();
    h.steps(2);
    h.shot("rim-picked", &format!("2: Edge mode, the hole's rim picked ({} edges)", rim.len()));
    h.key(egui::Key::B);
    h.steps(2);
    h.shot("bevel-b", "B: the rim bevelled at once (3 segments)");
    let p0 = pos2(900.0, 500.0);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(160.0, -60.0), 12, false);
    h.steps(2);
    h.shot("bevel-middle", "middle drag right: wider (live)");
    h.button(p0 + egui::vec2(160.0, -60.0), PointerButton::Middle, false);
    // the cutter moved again: the bevel finds its edges by their faces' ids
    h.key(egui::Key::Num4);
    h.st.sel_objs = vec![cyl];
    h.key(egui::Key::W);
    let (c, ends) = h.st.gizmo_axes().expect("gizmo");
    let (a, e) = (pos2(c.x, c.y), pos2(ends[2].x, ends[2].y));
    let from = a + (e - a) * 0.8;
    h.drag(PointerButton::Primary, from, from + (e - a).normalized() * 45.0, 8, true);
    h.shot("bevel-follows", "the cylinder moved again: the bevel stays on the hole's rim (face ids)");
    // the bar off: the corner comes back, the bevel stays
    if let Some(o) = h.st.scene.get_mut(base) {
        if let Some(b) = o.bools.iter_mut().find(|b| b.tool == bar) {
            b.on = false;
        }
    }
    h.st.sel_objs = vec![base];
    h.st.changed();
    h.steps(2);
    h.shot("bool-off", "the bar's Sub turned off in the outliner: the corner comes back");
    h.key(egui::Key::Q);
    let _ = (Tool::Select, Op::Sub);
}

fn scenario_faces(h: &mut H) {
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(60.0, 30.0, 40.0));
    let cyl = s.add("Cylinder", moved(mesh::cylinder(7.0, 50.0, 32), DVec3::new(14.0, -10.0, 0.0)));
    h.reset(s);
    h.st.sel_objs = vec![base, cyl];
    h.st.boolean(Op::Sub);
    h.st.apply(base);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.55;
    h.steps(2);
    h.shot("holed-block", "a block with a hole, applied: its top is one n-gon with a hole");
    // Face mode, the front face picked by a click, inset, then Shift + drag in: a pocket
    h.key(egui::Key::Num3);
    let front = DVec3::new(0.0, 15.0, 20.0);
    let pf = h.scr(front);
    h.click(pf);
    h.key(egui::Key::I);
    h.steps(2);
    h.shot("inset", "3: Face mode, the front face clicked, I: inset");
    let p0 = pos2(900.0, 500.0);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(120.0, 0.0), 10, true);
    h.shot("inset-middle", "middle drag: the inset wider");
    let pf = h.scr(front);
    h.hold(Modifiers::SHIFT);
    let n = h.scr(front + DVec3::new(0.0, 0.0, 1.0)) - pf;
    h.drag(PointerButton::Primary, pf, pf - n.normalized() * 60.0, 10, false);
    h.steps(2);
    h.shot("extrude-in", "Shift + drag into the part: the face goes in, it cuts (a pocket)");
    h.button(pf - n.normalized() * 60.0, PointerButton::Primary, false);
    h.hold(Modifiers::NONE);
    // the top face (with the hole) pulled up
    let top = DVec3::new(-15.0, 30.0, -10.0);
    let pt = h.scr(top);
    h.click(pt);
    h.hold(Modifiers::SHIFT);
    h.drag(PointerButton::Primary, pt, pt + egui::vec2(0.0, -60.0), 10, true);
    h.hold(Modifiers::NONE);
    h.shot("extrude-up", "the top face, holed, Shift + drag up: the hole goes up with it");
    // its border bevelled from Face mode (B), chamfer with C
    h.key(egui::Key::B);
    h.key(egui::Key::C);
    h.steps(2);
    h.shot("face-bevel", "B on the picked face: its border bevelled; C: chamfer");
    h.key(egui::Key::C);
    h.steps(2);
    h.shot("face-bevel-round", "C again: round");
}

fn scenario_cut(h: &mut H) {
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(60.0, 30.0, 40.0));
    h.reset(s);
    h.st.sel_objs = vec![base];
    h.st.active = Some(base);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.key(egui::Key::K);
    // the top's front edge, then its back edge: a cut across the top
    let a = h.scr(DVec3::new(-10.0, 30.0, 20.0));
    h.click(a);
    let b = h.scr(DVec3::new(10.0, 30.0, -20.0));
    h.move_to(b);
    h.steps(2);
    h.shot("cut-line", "K: Multi-Cut, a point on the top's front edge, the line to the pointer");
    h.click(b);
    let c = h.scr(DVec3::new(30.0, 20.0, -20.0));
    h.click(c);
    h.key(egui::Key::Enter);
    h.steps(2);
    h.shot("cut-done", "two more points across the top and down the side, Enter");
    // Ctrl + click: a loop round a fresh block
    let mut s2 = Scene::default();
    let b2 = s2.add("Block", mesh::cube(60.0, 30.0, 40.0));
    h.reset(s2);
    h.st.sel_objs = vec![b2];
    h.st.active = Some(b2);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.key(egui::Key::K);
    h.hold(Modifiers::CTRL);
    let d = h.scr(DVec3::new(30.0, 10.0, 20.0));
    h.move_to(d);
    h.steps(2);
    h.shot("cut-loop-preview", "Ctrl held over an upright edge: the loop a click would make, shown first");
    h.click(d);
    h.hold(Modifiers::NONE);
    h.key(egui::Key::Enter);
    h.steps(2);
    h.shot("cut-loop", "Ctrl + click on an upright edge: an edge loop round the block");
    // Maya's Multi-Cut on a fresh block: Shift in steps of 25 %, a corner
    // caught, Backspace, closed on the first point
    let mut s3 = Scene::default();
    let b3 = s3.add("Block", mesh::cube(60.0, 30.0, 40.0));
    h.reset(s3);
    h.st.sel_objs = vec![b3];
    h.st.active = Some(b3);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.key(egui::Key::K);
    let p1 = h.scr(DVec3::new(-8.0, 30.0, 20.0));
    h.click(p1);
    h.hold(Modifiers::SHIFT);
    let p2 = h.scr(DVec3::new(13.0, 30.0, -20.0));
    h.move_to(p2);
    h.steps(2);
    let t2 = h.st.cut_target(h.st.pointer, true);
    h.say(format!("shift target {t2:?}"));
    h.shot("cut-shift", "a point on the front edge, then Shift over the back edge: it steps by 25 % (the % shown)");
    h.click(p2);
    h.hold(Modifiers::NONE);
    let p3 = h.scr(DVec3::new(30.0, 30.0, 20.0)) + egui::vec2(4.0, 3.0);
    h.move_to(p3);
    h.steps(2);
    h.shot("cut-corner", "near the front right corner: the corner caught (a square), as Maya's");
    h.click(p3);
    let before = h.st.mesh_of(b3).map(|m| m.faces.len()).unwrap_or(0);
    h.key(egui::Key::Backspace);
    h.steps(2);
    let after = h.st.mesh_of(b3).map(|m| m.faces.len()).unwrap_or(0);
    h.say(format!("Backspace: faces {before} -> {after}"));
    h.shot("cut-back", "Backspace: the last point taken back");
    let p4 = h.scr(DVec3::new(30.0, 30.0, 0.0));
    h.click(p4);
    h.move_to(p1);
    h.steps(2);
    h.shot("cut-close-hover", "the pointer back on the first point (ringed): a click closes the chain");
    h.click(p1);
    h.steps(2);
    let faces = h.st.mesh_of(b3).map(|m| m.faces.len()).unwrap_or(0);
    let chk = h.st.mesh_of(b3).map(|m| format!("{}", forme_poly::mesh::check(m))).unwrap_or_default();
    h.say(format!("closed: {faces} faces, {chk}, chain open {}", h.st.cut.is_some()));
    h.key(egui::Key::Num3);
    h.steps(2);
    h.shot("cut-closed", "closed on its first point: the top cut in three (Face mode)");
    // a rectangle over the top: its 4 edges; B, the middle button for the width
    h.key(egui::Key::Num2);
    let a = h.scr(DVec3::new(-34.0, 30.0, 0.0)) + egui::vec2(-30.0, -150.0);
    let b = h.scr(DVec3::new(34.0, 30.0, 0.0)) + egui::vec2(30.0, 40.0);
    h.drag(PointerButton::Primary, a, b, 8, false);
    h.steps(2);
    h.shot("marquee", "2: Edge mode, a rectangle over the top");
    h.button(b, PointerButton::Primary, false);
    h.steps(2);
    let picked = h.st.sel_edges.len();
    h.key(egui::Key::B);
    let p0 = pos2(900.0, 500.0);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(60.0, -40.0), 8, true);
    h.shot("top-bevel", &format!("its {picked} edges picked, B, middle drag right: wider"));
}

fn scenario_bevel(h: &mut H) {
    // B in Object mode: every edge, the holes' rims too, of a live boolean
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(40.0, 24.0, 30.0));
    let cyl = s.add("Cylinder", moved(mesh::cylinder(6.0, 40.0, 32), DVec3::new(6.0, -8.0, 2.0)));
    let side = s.add("Cylinder", moved(turned_x(mesh::cylinder(4.0, 60.0, 24)), DVec3::new(-30.0, 10.0, -4.0)));
    h.reset(s);
    h.st.sel_objs = vec![base, cyl, side];
    h.st.boolean(Op::Sub);
    h.st.sel_objs = vec![base];
    h.st.camera.yaw = 0.75;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.key(egui::Key::B);
    h.steps(2);
    h.shot("all-edges", "Object mode, B: every edge bevelled, the two holes' rims too (3 segments)");
    let p0 = pos2(900.0, 500.0);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(-50.0, -20.0), 8, true);
    h.st.sel_objs.clear();
    h.st.camera.target = glam::Vec3::new(19.0, 23.0, 14.0);
    h.st.camera.dist = 14.0;
    h.steps(2);
    h.shot("corner", "close on a corner: three rounds meet in a patch of quads");
    if let Some(o) = h.st.scene.get_mut(base) {
        if let Some(b) = o.bevel_mut() {
            b.opt.segments = 3;
        }
    }
    h.st.changed();
    h.steps(2);
    h.shot("corner-3", "the same corner with 3 segments: three quads round a triangle");
    h.st.camera.target = glam::Vec3::new(6.0, 24.0, 2.0);
    h.st.camera.dist = 40.0;
    h.steps(2);
    h.shot("rim", "close on the hole's rim: the round goes all the way round");
    h.st.frame_all();
    h.st.sel_objs = vec![side];
    if let Some(o) = h.st.scene.get_mut(side) {
        o.base.translate(DVec3::new(0.0, 4.0, 6.0));
    }
    h.st.changed();
    h.steps(2);
    h.shot("side-moved", "the side hole's cutter moved: the bevel made again round its new rim");
}

fn scenario_round(h: &mut H) {
    let mut s = Scene::default();
    let base = s.add("Cube", mesh::cube(20.0, 20.0, 20.0));
    h.reset(s);
    h.st.sel_objs = vec![base];
    h.key(egui::Key::B);
    h.st.set_bevel(base, 3.0, 4, false);
    h.st.sel_objs.clear();
    h.st.camera.target = glam::Vec3::new(8.0, 18.0, 8.0);
    h.st.camera.dist = 30.0;
    h.st.camera.yaw = 0.78;
    h.st.camera.pitch = 0.6;
    h.steps(2);
    h.shot("cube-round", "a cube, B, 3 mm and 4 segments: its corner");
}

fn scenario_stress(h: &mut H) {
    // booleans one after another, every way, kept live
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(80.0, 30.0, 50.0));
    let mut tools = Vec::new();
    for i in 0..6 {
        let x = -30.0 + i as f64 * 12.0;
        tools.push(s.add("Cylinder", moved(mesh::cylinder(4.0 + i as f64 * 0.5, 40.0, 24), DVec3::new(x, -5.0, (i as f64 - 2.5) * 5.0))));
    }
    let slot = s.add("Cube", moved(turned_x(mesh::cube(12.0, 100.0, 12.0)), DVec3::new(-50.0, 30.0, 0.0)));
    let boss = s.add("Cylinder", moved(mesh::cylinder(10.0, 12.0, 32), DVec3::new(25.0, 26.0, -10.0)));
    h.reset(s);
    let mut sel = vec![base];
    sel.extend(&tools);
    sel.push(slot);
    h.st.sel_objs = sel;
    h.st.boolean(Op::Sub);
    h.st.sel_objs = vec![base, boss];
    h.st.boolean(Op::Union);
    h.st.camera.yaw = 0.5;
    h.st.camera.pitch = 0.6;
    h.st.sel_objs.clear();
    h.steps(2);
    let ms = h.st.evals.get(&base).map(|e| e.ms).unwrap_or(0.0);
    h.shot("many", &format!("6 holes, a slot across, a boss on top: 8 live booleans, {ms:.0} ms"));
    // the slot moved down step by step (each one evaluated again)
    let mut worst = 0.0f64;
    for k in 0..10 {
        if let Some(o) = h.st.scene.get_mut(slot) {
            o.base.translate(DVec3::new(0.0, -1.5, 0.3 * k as f64));
        }
        h.st.changed();
        h.st.refresh();
        worst = worst.max(h.st.eval_ms);
    }
    h.steps(2);
    h.shot("many-moved", &format!("the slot moved 10 times: each evaluation at most {worst:.0} ms"));
}

/// Edge selection after booleans, then bevels on it (Romain, 3 Dec.,
/// 10 h 46: "un outil de sélection efficace des arêtes, tester la
/// robustesse des bevels là-dessus").
fn scenario_select(h: &mut H) {
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(80.0, 30.0, 50.0));
    let mut tools = Vec::new();
    for i in 0..6 {
        let x = -30.0 + i as f64 * 12.0;
        tools.push(s.add("Cylinder", moved(mesh::cylinder(4.0 + i as f64 * 0.5, 40.0, 24), DVec3::new(x, -5.0, (i as f64 - 2.5) * 5.0))));
    }
    let slot = s.add("Cube", moved(turned_x(mesh::cube(12.0, 100.0, 12.0)), DVec3::new(-50.0, 30.0, 0.0)));
    let boss = s.add("Cylinder", moved(mesh::cylinder(10.0, 12.0, 32), DVec3::new(25.0, 26.0, -10.0)));
    h.reset(s);
    let mut sel = vec![base];
    sel.extend(&tools);
    sel.push(slot);
    h.st.sel_objs = sel;
    h.st.boolean(Op::Sub);
    h.st.sel_objs = vec![base, boss];
    h.st.boolean(Op::Union);
    h.st.sel_objs = vec![base];
    h.st.active = Some(base);
    h.st.camera.yaw = 0.5;
    h.st.camera.pitch = 0.6;
    h.steps(2);
    h.key(egui::Key::Num2);
    h.hold(Modifiers::SHIFT);
    h.key(egui::Key::H);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.shot("seams", "2 then Shift + H: the booleans' seams, every hole's rims, the slot's, the boss's foot");
    h.key(egui::Key::H);
    h.steps(2);
    h.shot("hard", "H: every hard edge (faces meeting past 30°): the block's edges too, not the holes' facets");
    // one rim, by a double-click on one of its edges
    h.st.sel_edges.clear();
    let a = 7.5f64.to_radians(); // a rim edge's middle, not its point
    let p = h.scr(DVec3::new(-30.0 + 4.0 * a.cos(), 30.0, -12.5 + 4.0 * a.sin()));
    h.click(p);
    h.click(p);
    h.steps(2);
    let n = h.st.sel_edges.len();
    h.shot("rim-run", &format!("a double-click on a hole's rim: the whole rim ({n} edges), on along the hard edge going straightest"));
    h.key(egui::Key::Period);
    h.steps(2);
    let n = h.st.sel_edges.len();
    h.shot("grow", &format!(">: grown along the hard edges touching it ({n} edges)"));
    // the seams bevelled, then sized with the middle button
    h.hold(Modifiers::SHIFT);
    h.key(egui::Key::H);
    h.hold(Modifiers::NONE);
    h.key(egui::Key::B);
    h.steps(2);
    let c = pos2(800.0, 450.0);
    h.drag(egui::PointerButton::Middle, c, c + egui::vec2(60.0, -40.0), 8, true);
    h.steps(2);
    h.shot("seams-bevel", "B then a middle drag: the seams bevelled, live (move a cutter: it follows)");
    // the hard edges left bevelled again on top (a second bevel, the first stays)
    h.key(egui::Key::H);
    h.key(egui::Key::B);
    h.steps(2);
    h.st.sel_edges.clear();
    h.shot("second-bevel", "H then B again: a second bevel on what the first made, both live");
    // close-ups: the two holes crossing, the hole touching the slot's wall
    h.st.camera.target = glam::Vec3::new(24.0, 28.0, 10.0);
    h.st.camera.dist = 26.0;
    h.st.camera.yaw = 0.2;
    h.st.camera.pitch = 0.9;
    h.steps(2);
    h.shot("crossing-holes", "close: two holes crossing; the sliver between them bevelled thinner (it would fold)");
    h.st.camera.target = glam::Vec3::new(30.0, 26.0, 4.0);
    h.st.camera.dist = 22.0;
    h.st.camera.yaw = -0.3;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.shot("tangent", "close: a hole touching the slot's wall (tangent): its edges there stay sharp");
    // a cutter moved: everything follows
    if let Some(o) = h.st.scene.get_mut(tools[2]) {
        o.base.translate(DVec3::new(3.0, 0.0, 4.0));
    }
    h.st.changed();
    h.st.frame_all();
    h.st.camera.yaw = 0.5;
    h.st.camera.pitch = 0.6;
    h.steps(2);
    h.shot("cutter-moved", "a hole's cutter moved: both bevels made again round it");
}

/// Bevels that run into each other (Romain, 3 Dec., 11 h 58: "comment
/// gérer 2 bevels de 2 trous qui se rejoignent et se confondent ?"): three
/// holes closer to each other than the bevel is wide.
fn scenario_meet(h: &mut H) {
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(70.0, 20.0, 44.0));
    let a = s.add("Cylinder", moved(mesh::cylinder(6.0, 40.0, 32), DVec3::new(-6.75, -10.0, -3.0)));
    let b = s.add("Cylinder", moved(mesh::cylinder(6.0, 40.0, 32), DVec3::new(6.75, -10.0, -3.0)));
    let c = s.add("Cylinder", moved(mesh::cylinder(4.0, 40.0, 24), DVec3::new(0.0, -10.0, 7.5)));
    h.reset(s);
    h.st.sel_objs = vec![base, a, b, c];
    h.st.boolean(Op::Sub);
    h.st.sel_objs = vec![base];
    h.st.active = Some(base);
    h.st.camera.target = glam::Vec3::new(0.0, 18.0, 0.0);
    h.st.camera.dist = 62.0;
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.85;
    h.steps(2);
    h.key(egui::Key::Num2);
    h.hold(Modifiers::SHIFT);
    h.key(egui::Key::H);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.shot("meet-sel", "three holes 1.5 and 2.5 mm apart, their rims picked (Shift + H)");
    h.key(egui::Key::B);
    h.steps(2);
    // as it was: each bevel narrowed where it met the next one
    std::env::set_var("FORME_BEVEL_NO_MERGE", "1");
    h.st.set_bevel(base, 3.0, 1, true);
    h.st.sel_edges.clear();
    h.steps(2);
    h.shot("meet-before", "before: a 3 mm chamfer, narrowed between the holes (or left sharp)");
    std::env::remove_var("FORME_BEVEL_NO_MERGE");
    h.st.set_bevel(base, 3.0, 1, true);
    h.steps(2);
    h.shot("meet-chamfer", "now: the same 3 mm chamfer, full width, the three meeting in ridges");
    h.st.set_bevel(base, 3.0, 4, false);
    h.steps(2);
    h.shot("meet-round", "3 mm round in 4 segments");
    h.st.camera.target = glam::Vec3::new(0.0, 19.0, 1.0);
    h.st.camera.dist = 24.0;
    h.st.camera.yaw = 0.2;
    h.st.camera.pitch = 0.7;
    h.steps(2);
    h.shot("meet-close", "close: where the three rounds meet");
    // a cutter moved against the other: they cross, the bevels follow
    if let Some(o) = h.st.scene.get_mut(b) {
        o.base.translate(DVec3::new(-2.5, 0.0, 0.0));
    }
    h.st.changed();
    h.st.set_bevel(base, 3.0, 4, false);
    h.steps(2);
    h.shot("meet-crossing", "a hole moved into the other (they cross): the bevels made again");
    h.st.camera.target = glam::Vec3::new(0.0, 18.0, 0.0);
    h.st.camera.dist = 62.0;
    h.st.camera.yaw = 0.35;
    h.st.camera.pitch = 0.85;
    h.st.set_bevel(base, 5.0, 3, false);
    h.steps(2);
    h.shot("meet-wide", "5 mm: wider than the holes are apart everywhere");
}

/// A small hard-surface module made of boxes only (Romain, 3 Dec., 14 h
/// 49: "des formes cubiques cette fois… un petit asset hard surface"):
/// every hard edge bevelled, convex and concave ones together.
fn scenario_cubes(h: &mut H) {
    // FORME_CUBES_K: another layout of the battery (boxes moved, resized, turned)
    let a = poly_app::samples::cube_asset(std::env::var("FORME_CUBES_K").ok().and_then(|s| s.parse().ok()).unwrap_or(0));
    let body = a.body;
    let tools: Vec<u32> = a.tools.iter().map(|t| t.1).collect();
    h.reset(a.scene);
    let view = |h: &mut H, t: [f32; 3], dist: f32, yaw: f32, pitch: f32| {
        h.st.camera.target = glam::Vec3::from(t);
        h.st.camera.dist = dist;
        h.st.camera.yaw = yaw;
        h.st.camera.pitch = pitch;
        h.steps(2);
    };
    let whole = |h: &mut H| view(h, [0.0, 12.0, 0.0], 150.0, 0.6, 0.62);
    h.st.sel_objs.clear();
    whole(h);
    h.shot("cubes-tools", "the module: a body and 14 boxes (pocket, boss, 5 vents, a slot across them, notch, rail, rabbet, window, lug, V groove), all live booleans");
    // the cutters' wires hidden from here on
    for &t in &tools {
        if let Some(o) = h.st.scene.get_mut(t) {
            o.visible = false;
        }
    }
    h.st.changed();
    h.steps(2);
    h.shot("cubes-part", "the same with the cutters hidden");
    h.st.sel_objs = vec![body];
    h.st.active = Some(body);
    h.key(egui::Key::Num2);
    h.key(egui::Key::H);
    h.steps(2);
    let n = h.st.sel_edges.len();
    h.shot("cubes-hard", &format!("2 then H: every hard edge ({n}), convex and concave"));
    h.key(egui::Key::B);
    h.steps(2);
    h.st.sel_edges.clear();
    let shots: [(&str, [f32; 3], f32, f32, f32, &str); 4] = [
        ("whole", [0.0, 12.0, 0.0], 150.0, 0.6, 0.62, "the whole module"),
        ("vents", [26.0, 22.0, 8.0], 46.0, 0.5, 0.8, "the vents (ribs 2 mm wide) and the slot across them"),
        ("pocket", [-14.0, 22.0, -6.0], 70.0, -0.5, 0.75, "the pocket, its boss, the rabbet 2 mm behind its wall"),
        ("notch", [30.0, 18.0, -14.0], 60.0, 2.3, 0.6, "the corner notch and the window"),
    ];
    for (w, seg, chamfer, tag) in [(1.0, 1usize, true, "chamfer-1"), (1.0, 3, false, "round-1"), (2.0, 3, false, "round-2")] {
        h.st.set_bevel(body, w, seg, chamfer);
        h.steps(2);
        for (name, t, d, y, p, what) in shots {
            view(h, t, d, y, p);
            h.shot(&format!("cubes-{tag}-{name}"), &format!("{w} mm {}: {what}", if chamfer { "chamfer".to_string() } else { format!("round, {seg} segments") }));
        }
    }
}

/// The basics Romain listed on 3 Dec.: the camera, the keys as an AZERTY
/// keyboard sends them, Maya's nearest vertex, the gizmos (plane squares,
/// rings, cubes), the bevel's middle button (width, Shift: segments), the
/// primitives placed on faces. Real pointer and key events only.
fn scenario_basics(h: &mut H) {
    use egui::Key;
    let mut s = Scene::default();
    let cube = s.add("Cube", mesh::cube(20.0, 20.0, 20.0));
    h.reset(s);
    // the camera: Alt + left drag of 200 points
    let yaw0 = h.st.camera.yaw;
    h.hold(Modifiers::ALT);
    h.drag(PointerButton::Primary, pos2(900.0, 450.0), pos2(1100.0, 450.0), 10, true);
    h.hold(Modifiers::NONE);
    let turned = (h.st.camera.yaw - yaw0).to_degrees();
    h.say(format!("Alt + drag of 200 points: the view turned {turned:.0}°"));
    assert!(turned.abs() > 60.0, "the orbit is slow again");
    h.st.camera.yaw = 0.7;
    h.st.camera.pitch = 0.5;
    h.st.frame_all();
    h.steps(2);
    // Vertex mode: the pointer in the middle of the top face, towards a corner
    h.st.sel_objs = vec![cube];
    h.key(Key::Num1);
    let top = h.scr(DVec3::new(3.0, 20.0, 2.0));
    h.move_to(top);
    h.steps(2);
    h.shot("vertex-near", "Vertex mode, the pointer on the top face far from any point: the nearest corner is ringed");
    h.click(top);
    h.say(format!("clicked on the face: {} point picked", h.st.sel_verts.len()));
    assert_eq!(h.st.sel_verts.len(), 1);
    // W as AZERTY sends it (typed W, at QWERTY's Z place): the move gizmo
    h.key_as(Key::W, Key::Z);
    assert_eq!(h.st.tool, Tool::Move);
    h.move_to(pos2(300.0, 700.0));
    h.shot("move-gizmo", "W: the move gizmo on the point, its three plane squares");
    let planes = h.st.gizmo_planes().expect("planes");
    let mid = |q: &[glam::Vec2; 4]| { let c = (q[0] + q[1] + q[2] + q[3]) / 4.0; pos2(c.x, c.y) };
    // the square square to Y: the point slides on the top face's plane
    let a = mid(&planes[1]);
    h.move_to(a);
    h.shot("plane-hover", "the pointer on the square square to Y: it lights");
    h.drag(PointerButton::Primary, a, a + egui::vec2(-70.0, 30.0), 8, false);
    h.shot("plane-drag", "dragged: the point moves in X and Z only");
    h.button(a + egui::vec2(-70.0, 30.0), PointerButton::Primary, false);
    let m = h.mesh(cube);
    let moved_y = m.pos.iter().filter(|p| (p.y - 20.0).abs() > 1e-9 && p.y > 1.0).count();
    h.say(format!("after the plane drag: {} points off the top's height", moved_y));
    assert_eq!(moved_y, 0);
    // Ctrl + Z as AZERTY sends it (typed Z, at QWERTY's W place)
    let n = h.st.undo.len();
    h.hold(Modifiers::CTRL);
    h.key_as(Key::Z, Key::W);
    h.hold(Modifiers::NONE);
    h.say(format!("Ctrl + Z (AZERTY): {} undo steps → {}, tool {:?}", n, h.st.undo.len(), h.st.tool));
    assert_eq!(h.st.undo.len() + 1, n);
    assert_eq!(h.st.tool, Tool::Move);
    // Object mode, E: the rings; one dragged
    h.key(Key::Num4);
    h.st.sel_objs = vec![cube];
    h.st.active = Some(cube);
    h.key(Key::E);
    assert_eq!(h.st.tool, Tool::Rotate);
    h.steps(2);
    let ring = h.st.gizmo_ring(1);
    let g = ring[ring.len() / 8];
    let g = pos2(g.x, g.y);
    h.move_to(g);
    h.shot("rotate-gizmo", "E: three rings, the one under the pointer lit");
    h.drag(PointerButton::Primary, g, g + egui::vec2(60.0, 10.0), 8, false);
    h.shot("rotate-drag", "the Y ring dragged: the cube turns by 15° steps");
    h.button(g + egui::vec2(60.0, 10.0), PointerButton::Primary, false);
    // R: the side squares (Forme NURBS's); the top one dragged up
    h.key(Key::R);
    assert_eq!(h.st.tool, Tool::Scale);
    h.steps(2);
    let top = h.st.gizmo_sides().into_iter().find(|(p, _)| *p == nurbs_app::gizmo::Part::Side(1, true)).expect("the top side's square");
    let e = top.1;
    h.drag(PointerButton::Primary, e, e + egui::vec2(0.0, -40.0), 8, false);
    h.shot("scale-drag", "R: the top side's square dragged up, the cube grows along Y only");
    h.button(e + egui::vec2(0.0, -40.0), PointerButton::Primary, false);
    let (lo, hi) = h.mesh(cube).bounds().unwrap();
    h.say(format!("after rotate and scale: the cube is {:.1} × {:.1} × {:.1}", hi.x - lo.x, hi.y - lo.y, hi.z - lo.z));
    // undo both, Q
    h.hold(Modifiers::CTRL);
    h.key_as(Key::Z, Key::W);
    h.key_as(Key::Z, Key::W);
    h.hold(Modifiers::NONE);
    h.key_as(Key::Q, Key::A);
    assert_eq!(h.st.tool, Tool::Select);
    // the bevel: B, the middle button alone its width, with Shift its segments
    h.key(Key::B);
    let (w0, s0) = h.st.last_value().unwrap();
    let p0 = pos2(900.0, 600.0);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(120.0, -80.0), 10, true);
    let (w1, s1) = h.st.last_value().unwrap();
    h.say(format!("middle drag (120 right, 80 up): width {w0} → {w1}, segments {s0} → {s1}"));
    assert!(w1 > w0 && s1 == s0);
    h.shot("bevel-width", "B then a middle drag: the width alone");
    h.hold(Modifiers::SHIFT);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(80.0, 60.0), 10, true);
    h.hold(Modifiers::NONE);
    let (w2, s2) = h.st.last_value().unwrap();
    h.say(format!("Shift + middle drag (80 right): width {w1} → {w2}, segments {s1} → {s2}"));
    assert!(w2 == w1 && s2 > s1);
    h.shot("bevel-segments", "Shift held: the segments alone");
    // Shift let go on the way: the width again, from where it is
    h.hold(Modifiers::SHIFT);
    h.drag(PointerButton::Middle, p0, p0 + egui::vec2(-48.0, 0.0), 6, false);
    h.hold(Modifiers::NONE);
    h.move_to(p0 + egui::vec2(-48.0, 0.0));
    h.move_to(p0 + egui::vec2(-90.0, 0.0));
    h.button(p0 + egui::vec2(-90.0, 0.0), PointerButton::Middle, false);
    let (w3, s3) = h.st.last_value().unwrap();
    h.say(format!("Shift + drag left then Shift let go: width {w2} → {w3}, segments {s2} → {s3}"));
    assert!(s3 < s2 && w3 < w2);
    // a cylinder: its chip clicked, it follows the pointer on the cube's
    // faces and the ground, a click puts it
    h.st.sel_objs.clear();
    h.st.arm_create(Prim::Cylinder);
    let side = h.scr(DVec3::new(10.0, 9.0, 3.0));
    h.move_to(side);
    h.steps(2);
    h.shot("place-side", "Cylinder armed: on the cube's side under the pointer, standing along the face's normal");
    let topc = h.scr(DVec3::new(0.5, 20.0, 0.5));
    h.move_to(topc);
    h.steps(2);
    h.shot("place-top", "near the top face's middle: caught on it");
    let ground = pos2(1250.0, 700.0);
    h.move_to(ground);
    h.steps(2);
    h.shot("place-ground", "off the part: on the ground, whole millimetres");
    h.move_to(topc);
    h.click(topc);
    h.say(format!("clicked: {} objects, tool {:?}, picked {:?}", h.st.scene.objects.len(), h.st.tool, h.st.sel_objs));
    assert_eq!(h.st.scene.objects.len(), 2);
    assert_eq!(h.st.tool, Tool::Select);
    h.shot("placed", "a click: the cylinder is put there and picked");
    // Esc while one follows: nothing stays
    h.st.arm_create(Prim::Sphere);
    h.move_to(ground);
    h.key(Key::Escape);
    assert_eq!(h.st.scene.objects.len(), 2);
    // a double-click on a chip: at the world's centre
    h.st.create_at_origin(Prim::Sphere);
    h.hold(Modifiers::CTRL);
    h.key_as(Key::Z, Key::W);
    h.key_as(Key::Z, Key::W);
    h.hold(Modifiers::NONE);
    h.say(format!("two Ctrl + Z: {} object left", h.st.scene.objects.len()));
    assert_eq!(h.st.scene.objects.len(), 1);
}

/// Romain, 5 déc. 9 h 41: the pop-up on a face of the Sub cylinder's own
/// bevel (shared into the part), then its sliders dragged by the pointer:
/// a press that does not move changes nothing, 40 points along the width
/// track go by a ratio (not mm), Shift is ten times finer, the segments go
/// a step per 1/11 of the track, Ctrl + Z puts it back.
#[allow(deprecated)]
fn scenario_sliders(h: &mut H) {
    let sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore3-4dec.fpoly")).unwrap()).unwrap();
    h.reset(sc);
    h.st.camera.target = glam::Vec3::new(10.78, 5.95, -1.08);
    h.st.camera.dist = 40.0;
    h.steps(2);
    let shared = h.st.evals.get(&9).and_then(|e| e.shared_bevel.iter().find(|(_, s)| **s == (11, 0)).map(|(f, _)| *f));
    h.st.active = Some(9);
    h.st.sel_objs = vec![9];
    h.st.mode = Mode::Face;
    h.st.sel_faces = shared.into_iter().collect();
    h.steps(3);
    h.shot("sliders-shared", "a face of the cylinder's own bevel picked: the cylinder's bevel in the pop-up");
    let width = |h: &H| h.st.scene.get(11).and_then(|o| o.bevels.first()).map(|b| (b.opt.width, b.opt.segments)).unwrap();
    let track = |h: &H, l: &str| h.ctx.data(|d| d.get_temp::<Rect>(egui::Id::new(("pslider-track", l.to_string())))).expect("track drawn");
    let w0 = width(h);
    let r = track(h, "Width");
    h.say(format!("width track {:.0} pt long, at {:?}; width {:.3}, segments {}", r.width(), r.center(), w0.0, w0.1));
    // a press that does not move
    let at = r.center();
    h.drag(PointerButton::Primary, at, at, 1, true);
    h.say(format!("pressed, not moved: {:.3}", width(h).0));
    assert_eq!(width(h).0, w0.0);
    h.drag(PointerButton::Primary, at, at + egui::vec2(40.0, 0.0), 8, true);
    let w1 = width(h).0;
    h.say(format!("40 pt right: {:.3} ({:.2}×)", w1, w1 / w0.0));
    h.hold(Modifiers::SHIFT);
    h.drag(PointerButton::Primary, at, at - egui::vec2(40.0, 0.0), 8, true);
    h.hold(Modifiers::NONE);
    let w2 = width(h).0;
    h.say(format!("40 pt left with Shift: {:.3} ({:.2}×)", w2, w2 / w1));
    h.drag(PointerButton::Primary, at, at - egui::vec2(r.width(), 0.0), 12, true);
    let w4 = width(h).0;
    h.say(format!("the whole track left: {:.3} ({:.2}×)", w4, w4 / w2));
    h.shot("sliders-width", "the width dragged");
    let r = track(h, "Segments");
    let at = r.center();
    h.drag(PointerButton::Primary, at, at + egui::vec2(16.0 * 2.0 + 2.0, 0.0), 8, true);
    h.say(format!("segments track 2 steps right: {}", width(h).1));
    h.shot("sliders-segments", "two more segments");
    h.hold(Modifiers::CTRL);
    h.key_as(egui::Key::Z, egui::Key::W);
    h.key_as(egui::Key::Z, egui::Key::W);
    h.key_as(egui::Key::Z, egui::Key::W);
    h.hold(Modifiers::NONE);
    let w3 = width(h);
    h.say(format!("three Ctrl + Z: {:.3}, {}", w3.0, w3.1));
}

/// FORME_DOC: a saved scene (.fpoly) as it opens, then close on the point
/// FORME_AT = "x,y,z" (FORME_DIST mm away, FORME_YAW / FORME_PITCH).
fn scenario_doc(h: &mut H) {
    let Ok(path) = std::env::var("FORME_DOC") else { return };
    let sc: Scene = serde_json::from_slice(&std::fs::read(&path).expect("FORME_DOC")).expect("a scene");
    h.reset(sc);
    h.shot("doc", "the scene as saved");
    let num = |k: &str, d: f32| std::env::var(k).ok().and_then(|s| s.parse().ok()).unwrap_or(d);
    if let Ok(at) = std::env::var("FORME_AT") {
        let v: Vec<f32> = at.split(',').filter_map(|x| x.trim().parse().ok()).collect();
        if v.len() == 3 {
            h.st.camera.target = glam::Vec3::new(v[0], v[1], v[2]);
            h.st.camera.dist = num("FORME_DIST", 30.0);
            h.st.camera.yaw = num("FORME_YAW", 0.78);
            h.st.camera.pitch = num("FORME_PITCH", 0.6);
            h.steps(2);
            h.shot("doc-close", "close on the point asked");
            h.st.mode = Mode::Edge;
            h.st.active = h.st.scene.objects.first().map(|o| o.id);
            h.steps(2);
            h.shot("doc-wire", "the same with its edges");
            // FORME_POPUP=1: a face of a bevel picked (Face mode), then a
            // boolean's tool picked (Object mode): the pop-up of each
            if std::env::var("FORME_POPUP").is_ok() {
                let base = h.st.scene.objects.iter().find(|o| !o.bevels.is_empty()).map(|o| o.id);
                if let Some(base) = base {
                    h.st.refresh();
                    let face = h.st.evals.get(&base).and_then(|e| e.bevel_of.iter().map(|(f, k)| (*k, *f)).max()).map(|(_, f)| f);
                    h.st.active = Some(base);
                    h.st.sel_objs = vec![base];
                    h.st.mode = Mode::Face;
                    h.st.sel_faces = face.into_iter().collect();
                    h.steps(2);
                    h.say(format!("bevel face picked: {:?}", face));
                    h.shot("doc-popup-bevel", "a face of the bevel picked: its controls in the pop-up");
                    let tool = h.st.scene.objects.iter().find(|o| o.tool_of == Some(base)).map(|o| o.id);
                    if let Some(tool) = tool {
                        h.st.mode = Mode::Object;
                        h.st.sel_faces.clear();
                        h.st.sel_objs = vec![tool];
                        h.st.active = Some(tool);
                        h.steps(2);
                        h.shot("doc-popup-bool", "the boolean's tool picked: the boolean and the bevels on its seam");
                    }
                }
            }
            // FORME_BEVEL = a width: every hard edge bevelled (B in Object
            // mode), stopped at its limit, then each point on its own
            if let Some(w) = std::env::var("FORME_BEVEL").ok().and_then(|v| v.parse::<f64>().ok()) {
                let id = h.st.scene.objects.first().map(|o| o.id).unwrap();
                h.st.mode = Mode::Object;
                h.st.sel_objs = vec![id];
                h.st.active = Some(id);
                h.st.bevel();
                let segs = num("FORME_SEGS", 3.0) as usize;
                h.st.set_bevel(id, w, segs, false);
                h.steps(2);
                let r = h.st.readout.clone().unwrap_or_default();
                h.say(format!("stop on: {r}"));
                h.shot("doc-bevel-stop", &format!("B, {w} mm asked, stopped at its limit: {r}"));
                if let Some(b) = h.st.scene.get_mut(id).and_then(|o| o.bevel_mut()) {
                    b.opt.stop = false;
                }
                h.st.set_bevel(id, w, segs, false);
                h.steps(2);
                let r = h.st.readout.clone().unwrap_or_default();
                h.say(format!("stop off: {r}"));
                h.shot("doc-bevel-local", &format!("the same, each point on its own: {r}"));
            }
        }
    }
}

/// Romain's image 2 of 3 Dec. (21 h 37): a box whose edges are rounded,
/// a cylinder cutting through those rounds (Sub), then the hole's rim
/// bevelled: where the rim crosses the rounds.
fn scenario_rim(h: &mut H) {
    let mut s = Scene::default();
    let base = s.add("Cube", mesh::cube(20.0, 20.0, 20.0));
    let r = std::env::var("FORME_RIM_R").ok().and_then(|v| v.parse().ok()).unwrap_or(9.0);
    let cx = std::env::var("FORME_RIM_X").ok().and_then(|v| v.parse().ok()).unwrap_or(2.0);
    let cz = std::env::var("FORME_RIM_Z").ok().and_then(|v| v.parse().ok()).unwrap_or(-3.0);
    let cyl = s.add("Cylinder", moved(mesh::cylinder(r, 40.0, 40), DVec3::new(cx, -10.0, cz)));
    h.reset(s);
    // the box's edges rounded first (a bevel on every hard edge)
    h.st.sel_objs = vec![base];
    h.st.active = Some(base);
    h.st.mode = Mode::Object;
    h.st.bevel();
    let w1 = std::env::var("FORME_RIM_W1").ok().and_then(|v| v.parse().ok()).unwrap_or(2.5);
    h.st.set_bevel(base, w1, 3, false);
    h.st.commit();
    // the cylinder made a Sub
    h.st.sel_objs = vec![base, cyl];
    h.st.boolean(Op::Sub);
    h.st.sel_objs = vec![];
    h.st.camera.yaw = 0.5;
    h.st.camera.pitch = 0.7;
    h.steps(2);
    h.shot("rim-holed", "a box rounded on every edge, a cylinder cut through the rounds (Sub, hidden: not picked)");
    // the rim: the hole's seams, bevelled
    h.st.select_seams(Some(cyl), false);
    let n = h.st.sel_edges.len();
    h.st.bevel();
    h.st.set_bevel(base, 1.0, 3, false);
    h.steps(2);
    let rd = h.st.readout.clone().unwrap_or_default();
    h.say(format!("rim {n} edges: {rd}"));
    h.shot("rim-bevel", &format!("its rim ({n} edges) bevelled 1 mm, 3 segments: {rd}"));
    h.st.mode = Mode::Edge;
    h.steps(2);
    h.shot("rim-bevel-wire", "the same with its edges");
    h.st.camera.dist *= 0.45;
    h.st.camera.target = glam::Vec3::new(cx as f32 - 2.0, 20.0, cz as f32 + r as f32 * 0.4);
    h.steps(2);
    h.shot("rim-close", "close on where the rim crosses the rounds");
}

/// The tools brought over from the NURBS tab: Delete Edge, the marking
/// menu by mode, Fill Hole, Bridge, Merge, Isolate.
fn scenario_tools(h: &mut H) {
    let report = |h: &mut H, id: u32| {
        let r = h.st.mesh_of(id).map(|m| format!("{} · volume {:.1}", forme_poly::mesh::check(m), m.volume())).unwrap_or_default();
        h.say(r);
    };
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(60.0, 30.0, 40.0));
    h.reset(s);
    h.st.sel_objs = vec![base];
    h.st.active = Some(base);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    // a loop, then its edges deleted (Maya's Delete Edge): the block again
    h.key(egui::Key::K);
    h.hold(Modifiers::CTRL);
    let d = h.scr(DVec3::new(30.0, 12.0, 20.0));
    h.click(d);
    h.hold(Modifiers::NONE);
    h.key(egui::Key::Enter);
    h.st.set_mode(Mode::Edge);
    h.steps(2);
    h.shot("tools-loop", "a loop round the block (Multi-Cut, Ctrl + click), its edges picked");
    h.key(egui::Key::Delete);
    h.steps(2);
    report(h, base);
    h.shot("tools-delete-edge", "Del in Edge mode: the loop's edges deleted, their faces made one again");
    // the top face deleted, then the marking menu in Face mode: Fill Hole
    h.key(egui::Key::Num3);
    let top = h.scr(DVec3::new(0.0, 30.0, 0.0));
    h.click(top);
    h.key(egui::Key::Delete);
    h.steps(2);
    report(h, base);
    h.shot("tools-open", "the top face deleted: the block is open");
    let at = h.scr(DVec3::new(-10.0, 15.0, 20.0));
    h.move_to(at);
    h.button(at, PointerButton::Secondary, true);
    h.st.now += 0.5;
    let nw = at + egui::vec2(-60.0, -60.0);
    for k in 1..=6 {
        h.move_to(at + (nw - at) * (k as f32 / 6.0));
    }
    h.steps(2);
    h.shot("tools-marking-face", "the marking menu in Face mode: Edge up, Face down, Vertex left; Extrude, Inset, Bridge, Fill Hole");
    h.button(nw, PointerButton::Secondary, false);
    h.steps(2);
    report(h, base);
    h.shot("tools-filled", "Fill Hole from the marking menu: the top closed again by one face");
    // Bridge: two blocks in one object, their facing faces
    let mut two = mesh::cube(16.0, 16.0, 16.0);
    let mut b = mesh::cube(16.0, 16.0, 16.0);
    b.translate(DVec3::new(40.0, 0.0, 0.0));
    two.append(&b);
    let mut s2 = Scene::default();
    let tb = s2.add("Two blocks", two);
    h.reset(s2);
    h.st.sel_objs = vec![tb];
    h.st.active = Some(tb);
    h.st.camera.yaw = 0.9;
    h.st.camera.pitch = 0.45;
    h.st.camera.target = glam::Vec3::new(20.0, 8.0, 0.0);
    h.st.set_mode(Mode::Face);
    let ids: Vec<u32> = {
        let m = h.st.mesh_of(tb).unwrap();
        let f1 = (0..m.faces.len()).find(|&f| m.face_normal(f).x > 0.9 && (m.face_centre(f).x - 8.0).abs() < 1e-6).unwrap();
        let f2 = (0..m.faces.len()).find(|&f| m.face_normal(f).x < -0.9 && (m.face_centre(f).x - 32.0).abs() < 1e-6).unwrap();
        vec![m.faces[f1].id, m.faces[f2].id]
    };
    h.st.sel_faces = ids;
    h.steps(2);
    h.shot("tools-bridge-picked", "two blocks in one object, their facing faces picked");
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::B);
    h.hold(Modifiers::NONE);
    h.steps(2);
    report(h, tb);
    h.shot("tools-bridge", "Ctrl + B in Face mode: Bridge, the two faces joined by four quads");
    // Merge: two top corners of a block
    let mut s3 = Scene::default();
    let mb = s3.add("Block", mesh::cube(30.0, 20.0, 30.0));
    h.reset(s3);
    h.st.sel_objs = vec![mb];
    h.st.active = Some(mb);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.5;
    h.st.set_mode(Mode::Vertex);
    h.st.sel_verts = vec![6, 7];
    h.steps(2);
    h.shot("tools-merge-picked", "two top corners picked (Vertex mode)");
    h.key(egui::Key::M);
    h.steps(2);
    report(h, mb);
    h.shot("tools-merge", "M: merged at their middle, the top's edge gone (a wedge)");
    // Isolate
    let mut s4 = Scene::default();
    let a = s4.add("Block", mesh::cube(30.0, 20.0, 30.0));
    let _c = s4.add("Cylinder", moved(mesh::cylinder(8.0, 30.0, 32), DVec3::new(40.0, 0.0, 0.0)));
    h.reset(s4);
    h.st.sel_objs = vec![a];
    h.st.active = Some(a);
    h.st.camera.yaw = 0.6;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.shot("tools-isolate-before", "two objects, the block picked");
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::I);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.shot("tools-isolate", "Ctrl + I: the block alone, the camera where it was");
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::I);
    h.hold(Modifiers::NONE);
    h.steps(2);
    h.say(format!("isolate after the second Ctrl + I: {:?}", h.st.isolate.is_some()));
    // Mirror: a block across the X plane with an extrusion on its +X side
    let mut s5 = Scene::default();
    let mut blk = mesh::cube(24.0, 16.0, 20.0);
    blk.translate(DVec3::new(6.0, 0.0, 0.0));
    let side = (0..blk.faces.len()).find(|&f| blk.face_normal(f).x > 0.9).unwrap();
    let blk = forme_poly::ops::inset(&blk, &[side], 4.0).mesh;
    let side = (0..blk.faces.len()).filter(|&f| blk.face_normal(f).x > 0.9).max_by(|&a, &b| blk.face_centre(a).y.total_cmp(&blk.face_centre(b).y).then(blk.face_area(b).total_cmp(&blk.face_area(a)))).unwrap();
    let blk = forme_poly::ops::extrude(&blk, &[side], 8.0).mesh;
    let mo = s5.add("Block", blk);
    h.reset(s5);
    h.st.sel_objs = vec![mo];
    h.st.active = Some(mo);
    h.st.camera.yaw = 0.3;
    h.st.camera.pitch = 0.5;
    h.steps(2);
    h.shot("tools-mirror-before", "a block across the X plane, an extrusion on its +X side");
    h.hold(Modifiers::ALT);
    h.key(egui::Key::M);
    h.hold(Modifiers::NONE);
    h.key(egui::Key::A);
    h.steps(2);
    report(h, mo);
    h.shot("tools-mirror", "Alt + M: mirrored across X, the side with most of it kept, the faces across the plane made one");
    // Duplicate faces: the top copied apart and moved up
    h.key(egui::Key::Num3);
    let topp = h.scr(DVec3::new(0.0, 16.0, 0.0));
    h.click(topp);
    h.hold(Modifiers::CTRL);
    h.key(egui::Key::D);
    h.hold(Modifiers::NONE);
    let copy = h.st.active;
    if let Some(c) = copy {
        if let Some(o) = h.st.scene.get_mut(c) {
            o.base.translate(DVec3::new(0.0, 12.0, 0.0));
        }
        h.st.changed();
        h.st.refresh();
        report(h, c);
    }
    h.steps(2);
    h.shot("tools-duplicate-faces", "Ctrl + D in Face mode: the top face copied into an object of its own (moved up 12)");
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let out = args.get(1).cloned().unwrap_or("shots/poly".into());
    let only = args.get(2).cloned().unwrap_or_default();
    let mut h = H::new(&out);
    let all: [(&str, fn(&mut H)); 14] = [("doc", scenario_doc), ("sliders", scenario_sliders), ("rim", scenario_rim), ("tools", scenario_tools), ("basics", scenario_basics), ("cubes", scenario_cubes), ("meet", scenario_meet), ("select", scenario_select), ("round", scenario_round), ("booleans", scenario_booleans), ("faces", scenario_faces), ("cut", scenario_cut), ("bevel", scenario_bevel), ("stress", scenario_stress)];
    for (name, f) in all {
        if name.starts_with(&only) {
            eprintln!("== {name}");
            f(&mut h);
        }
    }
    std::fs::write(format!("{out}/poly.txt"), &h.log).ok();
    let _ = Mode::Object;
}
