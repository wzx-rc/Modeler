//! The frame times written to a file (Documents/Forme NURBS/perf.txt), so
//! that a slow iPad can be measured without anyone reading the screen: one
//! line per gesture (its frames, where each frame's time went, the kernel's
//! answers meanwhile), one per fine build after it, one per frame that hangs
//! outside a gesture. Romain sends the file from the Files app.

use std::io::Write;
use std::path::PathBuf;

/// Where one frame's time went (ms): since the frame before, the app's tick
/// (`idle`: the kernel's answers taken, the session saved), the interface
/// (egui's pass: tools, picking, drawing lists), its tessellation, the
/// wait for the screen's next image (the GPU still busy with the last one),
/// the drawing (meshes uploaded, commands encoded and sent).
#[derive(Clone, Copy, Default, Debug)]
pub struct FrameTimes {
    pub between: f32,
    pub idle: f32,
    pub ui: f32,
    pub tess: f32,
    pub acquire: f32,
    pub draw: f32,
}

impl FrameTimes {
    fn get(&self, k: usize) -> f32 {
        [self.between, self.idle, self.ui, self.tess, self.acquire, self.draw][k]
    }
}

const NAMES: [&str; 6] = ["frame", "tick", "ui", "tess", "wait gpu", "draw"];

/// A frame outside a gesture that took this long (ms) is written alone.
const HITCH: f32 = 120.0;
/// The file starts again past this size (the old one kept as perf-prev.txt).
const MAX_BYTES: u64 = 2 << 20;

#[derive(Default)]
pub struct PerfLog {
    path: Option<PathBuf>,
    live: bool,
    started: f64,
    frames: Vec<FrameTimes>,
    /// The kernel's answers during the gesture: ms, fine.
    answers: Vec<(f32, bool)>,
    model_gen: u64,
    /// A fine build is awaited after the gesture: since when (s).
    fine_after: Option<f64>,
    header: Option<String>,
}

fn stats(v: &mut [f32]) -> (f32, f32, f32) {
    if v.is_empty() {
        return (0.0, 0.0, 0.0);
    }
    v.sort_by(|a, b| a.total_cmp(b));
    let p = |q: f32| v[((v.len() - 1) as f32 * q).round() as usize];
    (p(0.5), p(0.9), *v.last().unwrap())
}

impl PerfLog {
    /// The log in `dir` (perf.txt), its first line `header` (the version,
    /// the screen) written with the first gesture.
    pub fn new(dir: PathBuf, header: String) -> PerfLog {
        let path = dir.join("perf.txt");
        if std::fs::metadata(&path).map(|m| m.len() > MAX_BYTES).unwrap_or(false) {
            let _ = std::fs::rename(&path, dir.join("perf-prev.txt"));
        }
        PerfLog { path: Some(path), header: Some(header), ..Default::default() }
    }

    fn write(&mut self, line: &str) {
        let Some(p) = &self.path else { return };
        let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(p) else { return };
        if let Some(h) = self.header.take() {
            let _ = writeln!(f, "\n==== {h}");
        }
        let _ = writeln!(f, "{line}");
    }

    /// One frame: `now` (s), whether a gesture is live, its times, the
    /// model's serial count, the kernel's last build (ms) and whether it was
    /// fine, the triangles drawn, what the app is doing (for the line).
    #[allow(clippy::too_many_arguments)]
    pub fn frame(&mut self, now: f64, live: bool, t: FrameTimes, model_gen: u64, round_ms: f32, fine: bool, tris: usize, what: impl FnOnce() -> String) {
        let answered = model_gen != self.model_gen;
        self.model_gen = model_gen;
        if live && !self.live {
            self.live = true;
            self.started = now;
            self.frames.clear();
            self.answers.clear();
            self.fine_after = None;
        }
        if self.live {
            self.frames.push(t);
            if answered {
                self.answers.push((round_ms, fine));
            }
            if !live {
                self.live = false;
                let secs = (now - self.started).max(1e-3);
                if self.frames.len() >= 4 {
                    let mut parts = vec![];
                    for (k, name) in NAMES.iter().enumerate() {
                        let mut v: Vec<f32> = self.frames.iter().skip(1).map(|f| f.get(k)).collect();
                        let (m, p90, max) = stats(&mut v);
                        parts.push(format!("{name} {m:.1}/{p90:.1}/{max:.0}"));
                    }
                    let mut k: Vec<f32> = self.answers.iter().map(|a| a.0).collect();
                    let (km, k90, kmax) = stats(&mut k);
                    let line = format!(
                        "{now:9.1} gesture {:.1} s · {} frames, {:.0} fps · {} · ms median/90%/max: {} · kernel {} answers ({:.1}/s) {km:.0}/{k90:.0}/{kmax:.0} ms · {tris} tri",
                        secs,
                        self.frames.len(),
                        self.frames.len() as f64 / secs,
                        what(),
                        parts.join(", "),
                        self.answers.len(),
                        self.answers.len() as f64 / secs,
                    );
                    self.write(&line);
                    self.fine_after = Some(now);
                }
            }
        } else {
            if answered && fine {
                if let Some(t0) = self.fine_after.take() {
                    let line = format!("{now:9.1}   fine model {round_ms:.0} ms to build, on screen {:.2} s after the release · {tris} tri", now - t0);
                    self.write(&line);
                }
            }
            if t.between > HITCH && now > 2.0 {
                let line = format!(
                    "{now:9.1} slow frame {:.0} ms (tick {:.0}, ui {:.0}, tess {:.0}, wait gpu {:.0}, draw {:.0}) · {} · {tris} tri",
                    t.between,
                    t.idle,
                    t.ui,
                    t.tess,
                    t.acquire,
                    t.draw,
                    what()
                );
                self.write(&line);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_gesture_is_one_line() {
        let dir = std::env::temp_dir().join(format!("forme-perf-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let _ = std::fs::remove_file(dir.join("perf.txt"));
        let mut log = PerfLog::new(dir.clone(), "test".into());
        let t = FrameTimes { between: 16.0, idle: 1.0, ui: 3.0, tess: 1.0, acquire: 5.0, draw: 2.0 };
        log.frame(5.0, false, t, 0, 0.0, false, 10, String::new);
        for i in 0..30 {
            log.frame(5.0 + i as f64 / 60.0, true, t, (i / 10) as u64, 80.0, false, 10, String::new);
        }
        log.frame(6.0, false, t, 3, 80.0, false, 10, || "Move".into());
        log.frame(6.5, false, t, 4, 300.0, true, 12, String::new);
        log.frame(7.0, false, FrameTimes { between: 400.0, ..t }, 4, 300.0, true, 12, || "Select".into());
        let s = std::fs::read_to_string(dir.join("perf.txt")).unwrap();
        assert!(s.contains("==== test"));
        assert!(s.contains("gesture") && s.contains("Move") && s.contains("kernel 3 answers"), "{s}");
        assert!(s.contains("fine model 300 ms"), "{s}");
        assert!(s.contains("slow frame 400 ms"), "{s}");
    }
}
