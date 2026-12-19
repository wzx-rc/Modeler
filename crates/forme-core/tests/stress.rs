//! How the engine holds up as an SDF object gets more shapes: the tank of
//! `demo::tank(n)` at several sizes (ignored; prints a table).
//! `cargo test --release -p forme-core --test stress -- --ignored --nocapture`
//! `FORME_STRESS_N=100,1000,4000` picks the sizes.

use forme_core::glam::Vec3;
use forme_core::{bricks::Bricks, compile, demo, mesh, tape::Tape};
use std::time::Instant;

fn ms(t: Instant) -> f64 {
    t.elapsed().as_secs_f64() * 1000.0
}

#[test]
#[ignore]
fn stress_probe() {
    let sizes: Vec<usize> = std::env::var("FORME_STRESS_N")
        .ok()
        .map(|s| s.split(',').filter_map(|v| v.trim().parse().ok()).collect())
        .unwrap_or_else(|| vec![100, 250, 500, 1000, 2000, 4000, 8000]);
    let fine = std::env::var("FORME_STRESS_FINE").map(|v| v != "0").unwrap_or(true);
    println!("shapes | scene ms | json kB / ms | fingerprint ms | compile ms | rows | tape ms | eval µs (max steps) | surface steps max | coarse ms / tris | fine ms / tris | bricks ms / n");
    for n in sizes {
        let t = Instant::now();
        let scene = demo::tank(n);
        let t_scene = ms(t);
        let t = Instant::now();
        let json = serde_json::to_string(&scene).unwrap();
        let t_json = ms(t);
        let t = Instant::now();
        let fp = forme_core::fingerprint::fingerprint(&scene);
        let t_fp = ms(t);
        let t = Instant::now();
        let prog = compile(&scene);
        let t_compile = ms(t);
        let t = Instant::now();
        let tape = Tape::parse(&prog);
        let t_tape = ms(t);
        let (lo, hi) = scene.bounds();
        // random points in the box: the cost of one evaluation
        let mut seed = 12345u64;
        let mut rnd = || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 11) as f32 / (1u64 << 53) as f32
        };
        let pts: Vec<Vec3> = (0..4000).map(|_| lo + (hi - lo) * Vec3::new(rnd(), rnd(), rnd())).collect();
        let t = Instant::now();
        let mut acc = 0.0;
        for p in &pts {
            acc += prog.dist(*p);
        }
        let t_eval = t.elapsed().as_secs_f64() * 1e6 / pts.len() as f64;
        let max_steps = pts.iter().map(|p| prog.steps(*p)).max().unwrap_or(0);
        // points on the surface, seen from 6 sides (the rays' last steps)
        let mut surf_max = 0;
        let c = (lo + hi) * 0.5;
        let ext = hi - lo;
        for dir in [Vec3::X, -Vec3::X, Vec3::Y, -Vec3::Y, Vec3::Z, -Vec3::Z] {
            for a in 0..24 {
                for b in 0..24 {
                    let (u, v) = (a as f32 / 23.0 - 0.5, b as f32 / 23.0 - 0.5);
                    let side = if dir.x != 0.0 { Vec3::new(0.0, u * ext.y, v * ext.z) } else if dir.y != 0.0 { Vec3::new(u * ext.x, 0.0, v * ext.z) } else { Vec3::new(u * ext.x, v * ext.y, 0.0) };
                    let o = c + side - dir * ext.length();
                    if let Some(t) = prog.raycast(o, dir, ext.length() * 2.0) {
                        surf_max = surf_max.max(prog.steps(o + dir * t));
                    }
                }
            }
        }
        let d = (hi - lo).length();
        let t = Instant::now();
        let m = mesh::dual_contour(&prog, lo, hi, (d / 80.0).max(0.25));
        let t_coarse = ms(t);
        let coarse_tris = m.triangle_count();
        let (t_fine, fine_tris) = if fine {
            let t = Instant::now();
            let m = mesh::dual_contour(&prog, lo, hi, (d / 200.0).max(0.1));
            (ms(t), m.triangle_count())
        } else {
            (0.0, 0)
        };
        if std::env::var_os("FORME_STRESS_COMPARE").is_some() {
            // the whole program, for the same mesh
            std::env::set_var("FORME_MESH_NO_PRUNE", "1");
            let t = Instant::now();
            let w = mesh::dual_contour(&prog, lo, hi, (d / 80.0).max(0.25));
            let t_whole = ms(t);
            std::env::remove_var("FORME_MESH_NO_PRUNE");
            let same = w.positions.len() == m.positions.len() && w.indices == m.indices && w.positions.iter().zip(&m.positions).all(|(a, b)| a.distance(*b) < 1e-4) && w.materials == m.materials;
            let far = w.positions.iter().zip(&m.positions).map(|(a, b)| a.distance(*b)).fold(0.0f32, f32::max);
            println!("       whole program: {t_whole:.0} ms, {} tris, same mesh: {same} (largest move {far:.6})", w.triangle_count());
        }
        let pad = Vec3::splat(0.5 + d * 0.02);
        let t = Instant::now();
        let b = Bricks::build(&prog, lo - pad, hi + pad, 64, 200_000, 2);
        let t_bricks = ms(t);
        println!(
            "{n:>6} | {t_scene:>8.1} | {:>6} / {t_json:>5.1} | {t_fp:>8.2} {:x} | {t_compile:>10.1} | {:>5} | {t_tape:>6.1}{} | {t_eval:>8.2} ({max_steps:>5}) | {surf_max:>5} | {t_coarse:>8.0} / {coarse_tris:>7} | {t_fine:>7.0} / {fine_tris:>8} | {t_bricks:>6.0} / {} {}",
            json.len() / 1024,
            fp & 0xffff,
            prog.code.len(),
            if tape.is_some() { "" } else { " (no tape)" },
            b.brick_count(),
            if acc.is_nan() { "nan" } else { "" },
        );
    }
}
