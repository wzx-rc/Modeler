// No console window behind the app on Windows (a debug build keeps it).
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

//! Forme Poly: the desktop app.

use nurbs_app::theme;
use poly_app::draw::Drawer;
use poly_app::scene::Scene;
use poly_app::AppState;
use std::sync::Arc;
use std::time::Instant;
use winit::application::ApplicationHandler;
use winit::event::WindowEvent;
use winit::event_loop::{ActiveEventLoop, ControlFlow, EventLoop};
use winit::window::{Window, WindowId};

struct Gfx {
    surface: wgpu::Surface<'static>,
    device: wgpu::Device,
    queue: wgpu::Queue,
    config: wgpu::SurfaceConfiguration,
    drawer: Drawer,
}

struct App {
    window: Option<Arc<Window>>,
    gfx: Option<Gfx>,
    st: AppState,
    ctx: egui::Context,
    egui_state: Option<egui_winit::State>,
    t0: Instant,
    redraw_until: f64,
    saved: (u64, f64),
}

impl App {
    fn new() -> Self {
        let ctx = egui::Context::default();
        theme::install(&ctx);
        let scene = poly_app::load_scene().unwrap_or_else(|| {
            let mut s = Scene::default();
            s.add("Cube", forme_poly::mesh::cube(20.0, 20.0, 20.0));
            s
        });
        let mut st = AppState::new(scene);
        st.frame_all();
        // an .obj named on the command line (or dropped on the exe) imported
        for a in std::env::args().skip(1) {
            if a.to_ascii_lowercase().ends_with(".obj") {
                st.import_obj(std::path::Path::new(&a));
            }
        }
        let saved = (st.rev, 0.0);
        App { window: None, gfx: None, st, ctx, egui_state: None, t0: Instant::now(), redraw_until: 0.0, saved }
    }

    fn now(&self) -> f64 {
        self.t0.elapsed().as_secs_f64()
    }

    fn frame(&mut self) {
        let (Some(window), Some(gfx), Some(es)) = (self.window.clone(), self.gfx.as_mut(), self.egui_state.as_mut()) else { return };
        if window.is_minimized() == Some(true) {
            return;
        }
        let raw = es.take_egui_input(&window);
        let st = &mut self.st;
        let mut out = self.ctx.run_pass(raw, |ctx| poly_app::run(ctx, st));
        es.handle_platform_output(&window, std::mem::take(&mut out.platform_output));
        let ppp = out.pixels_per_point;
        let paint = self.ctx.tessellate(std::mem::take(&mut out.shapes), ppp);
        let frame = match gfx.surface.get_current_texture() {
            wgpu::CurrentSurfaceTexture::Success(f) | wgpu::CurrentSurfaceTexture::Suboptimal(f) => f,
            _ => {
                gfx.surface.configure(&gfx.device, &gfx.config);
                window.request_redraw();
                return;
            }
        };
        let view = frame.texture.create_view(&Default::default());
        gfx.drawer.render(&gfx.device, &gfx.queue, &view, [gfx.config.width, gfx.config.height], ppp, &self.st, &paint, &mut out.textures_delta);
        window.pre_present_notify();
        gfx.queue.present(frame);
        // the scene saved every few seconds while it changes
        let now = self.now();
        if self.st.rev != self.saved.0 && now - self.saved.1 > 5.0 && self.st.press.is_none() {
            let _ = poly_app::save_scene(&self.st.scene);
            self.saved = (self.st.rev, now);
        }
        let busy = self.st.press.is_some() || self.st.toast.is_some() || self.st.marking.is_some();
        let egui_wants = out.viewport_output.get(&egui::ViewportId::ROOT).map(|v| v.repaint_delay.as_secs_f32() < 0.05).unwrap_or(false);
        if busy || egui_wants || now < self.redraw_until {
            window.request_redraw();
        }
    }
}

impl ApplicationHandler<()> for App {
    fn resumed(&mut self, el: &ActiveEventLoop) {
        if self.window.is_some() {
            return;
        }
        let attrs = Window::default_attributes().with_title(poly_app::version_title()).with_inner_size(winit::dpi::LogicalSize::new(1600.0, 900.0)).with_window_icon(theme::window_icon());
        let window = Arc::new(el.create_window(attrs).expect("window"));
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor::new_without_display_handle_from_env());
        let surface = instance.create_surface(window.clone()).expect("surface");
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions { power_preference: wgpu::PowerPreference::HighPerformance, compatible_surface: Some(&surface), ..Default::default() })).expect("adapter");
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor { label: Some("forme-poly"), required_limits: adapter.limits(), ..Default::default() })).expect("device");
        let size = window.inner_size();
        let mut config = surface.get_default_config(&adapter, size.width.max(1), size.height.max(1)).expect("surface config");
        let caps = surface.get_capabilities(&adapter);
        if let Some(f) = caps.formats.iter().copied().find(|f| f.is_srgb()) {
            config.format = f;
        }
        surface.configure(&device, &config);
        let drawer = Drawer::new(&device, config.format);
        self.ctx.set_zoom_factor(std::env::var("FORME_ZOOM").ok().and_then(|v| v.parse().ok()).unwrap_or(0.9));
        let es = egui_winit::State::new(self.ctx.clone(), egui::ViewportId::ROOT, &window, Some(window.scale_factor() as f32), None, Some(device.limits().max_texture_dimension_2d as usize));
        self.egui_state = Some(es);
        self.gfx = Some(Gfx { surface, device, queue, config, drawer });
        self.window = Some(window.clone());
        window.request_redraw();
    }

    fn window_event(&mut self, el: &ActiveEventLoop, _id: WindowId, event: WindowEvent) {
        let Some(window) = self.window.clone() else { return };
        if let Some(es) = self.egui_state.as_mut() {
            let _ = es.on_window_event(&window, &event);
        }
        match event {
            WindowEvent::CloseRequested => {
                let _ = poly_app::save_scene(&self.st.scene);
                el.exit();
            }
            WindowEvent::Resized(size) => {
                if let (Some(g), true) = (self.gfx.as_mut(), size.width > 0 && size.height > 0) {
                    g.config.width = size.width;
                    g.config.height = size.height;
                    g.surface.configure(&g.device, &g.config);
                }
                window.request_redraw();
            }
            WindowEvent::RedrawRequested => self.frame(),
            WindowEvent::DroppedFile(path) => {
                if path.extension().is_some_and(|e| e.eq_ignore_ascii_case("obj")) {
                    self.st.import_obj(&path);
                }
                window.request_redraw();
            }
            _ => {
                self.redraw_until = self.now() + 0.25;
                window.request_redraw();
            }
        }
    }

    fn about_to_wait(&mut self, el: &ActiveEventLoop) {
        el.set_control_flow(ControlFlow::Wait);
    }
}

fn main() {
    poly_app::journal::install();
    let event_loop = EventLoop::new().expect("event loop");
    let mut app = App::new();
    event_loop.run_app(&mut app).expect("run");
}
