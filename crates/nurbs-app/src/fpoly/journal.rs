//! What happened lately, for a crash: the last actions (keys, tools,
//! operations) and the scene before the last operation. A panic writes
//! them with its backtrace to Documents/Forme Poly/crash.log and
//! crash-scene.fpoly (the app has no console on Windows: it vanished with
//! no trace on 3 Dec.).

use std::collections::VecDeque;
use std::sync::Mutex;

static LINES: Mutex<VecDeque<String>> = Mutex::new(VecDeque::new());
static BEFORE: Mutex<Option<Vec<u8>>> = Mutex::new(None);

fn stamp() -> String {
    let s = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
    format!("{s:.2}")
}

/// One line of the journal (the last 60 are kept), also appended to
/// journal.txt so a session's end can be read after.
pub fn note(line: impl Into<String>) {
    let line = format!("{} {}", stamp(), line.into());
    if let Ok(mut l) = LINES.lock() {
        l.push_back(line);
        while l.len() > 60 {
            l.pop_front();
        }
    }
}

/// The scene as it was before the operation now made (an undo point).
pub fn before(scene: &crate::fpoly::scene::Scene) {
    if let Ok(data) = serde_json::to_vec(scene) {
        if let Ok(mut b) = BEFORE.lock() {
            *b = Some(data);
        }
    }
}

/// The panic hook: crash.log (message, place, backtrace, the journal) and
/// crash-scene.fpoly (the scene before the last operation).
pub fn install() {
    let default = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let dir = crate::fpoly::documents_dir();
        let lines: Vec<String> = LINES.try_lock().map(|l| l.iter().cloned().collect()).unwrap_or_default();
        let text = format!("---- panic · {} · unix {}\n{info}\n{}\n-- last actions\n{}\n", crate::fpoly::version_title(), stamp(), std::backtrace::Backtrace::force_capture(), lines.join("\n"));
        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("crash.log")) {
            use std::io::Write;
            let _ = f.write_all(text.as_bytes());
        }
        if let Ok(b) = BEFORE.try_lock() {
            if let Some(data) = b.as_ref() {
                let _ = std::fs::write(dir.join("crash-scene.fpoly"), data);
            }
        }
        default(info);
    }));
}
