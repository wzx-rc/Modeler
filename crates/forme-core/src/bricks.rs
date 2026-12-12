//! A sparse grid of bricks over an SDF object's field, for the raymarcher:
//! the field is sampled once, near its surface only, so that most steps of
//! a ray read a few numbers instead of running the whole program.
//!
//! The object's box is cut in coarse cells. Each cell keeps the field at its
//! centre; a cell the surface may cross (its centre nearer than its half
//! diagonal, with a margin) gets a brick: `n`³ samples over the cell, its
//! borders included, so that a point is read from one brick alone. Far from
//! the surface a cell gives a bound by its centre (the field changes by at
//! most the distance moved); in a brick the samples are mixed (trilinear)
//! less one sample step, their error. Only within a sample step or two of
//! the surface does the raymarcher run the program, which keeps the surface
//! exact (its edges, its normals).

use crate::program::Program;
use crate::tape::Tape;
use glam::Vec3;

/// Samples along a brick's edge (5 steps).
pub const BRICK: u32 = 6;

/// A cell with a brick: its centre is nearer the surface than this many
/// cells (the half diagonal, 0.87, and a margin for fields that are not
/// exact distances: blends, tapers, ellipsoids).
const BAND: f32 = 1.25;

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Bricks {
    /// The grid's corner, in the scene.
    pub lo: Vec3,
    /// A cell's side.
    pub cell: f32,
    pub dims: [u32; 3],
    /// Samples along a brick's edge.
    pub n: u32,
    /// Per cell (x fastest): the field at its centre, its brick (−1: none).
    pub cells: Vec<[f32; 2]>,
    /// The bricks' samples, `n`³ each, x fastest.
    pub data: Vec<f32>,
}

impl Bricks {
    /// The field of `prog` over the box `lo..hi`, in cells of about
    /// `cells` per the box's longest side (fewer when that would make more
    /// than `max_cells`), on `threads` threads.
    pub fn build(prog: &Program, lo: Vec3, hi: Vec3, cells: u32, max_cells: u32, threads: usize) -> Bricks {
        let ext = (hi - lo).max(Vec3::splat(1e-3));
        let mut h = ext.max_element() / cells.max(1) as f32;
        let vol = ext.x * ext.y * ext.z;
        h = h.max((vol / max_cells.max(1) as f32).cbrt());
        let dims = [(ext.x / h).ceil().max(1.0) as u32, (ext.y / h).ceil().max(1.0) as u32, (ext.z / h).ceil().max(1.0) as u32];
        let count = (dims[0] * dims[1] * dims[2]) as usize;
        let at = |i: usize| -> Vec3 {
            let x = i as u32 % dims[0];
            let y = (i as u32 / dims[0]) % dims[1];
            let z = i as u32 / (dims[0] * dims[1]);
            Vec3::new(x as f32, y as f32, z as f32)
        };
        let idx: Vec<usize> = (0..count).collect();
        let centres = par_map(&idx, threads, |&i| prog.eval(lo + (at(i) + Vec3::splat(0.5)) * h).0);
        // the cells the surface may cross
        let near: Vec<usize> = (0..count).filter(|&i| centres[i].abs() < h * BAND).collect();
        let n = BRICK;
        let tape = Tape::parse(prog);
        let step = h / (n - 1) as f32;
        let bricks: Vec<Vec<f32>> = par_map(&near, threads, |&i| {
            let c0 = lo + at(i) * h;
            // the program without the shapes too far to shape the surface
            // here: three cells and their reach (a pruned shape there is
            // farther than the surface, which a kept one makes)
            let small = tape.as_ref().map(|t| {
                let (blo, bhi) = (c0, c0 + Vec3::splat(h));
                let keep = |k: usize| {
                    let b = &t.bounds[k];
                    let g = Vec3::splat(b.pad + t.reach + 0.5 + 3.0 * h);
                    (b.lo - g).cmple(bhi).all() && (b.hi + g).cmpge(blo).all()
                };
                let mut code = vec![];
                t.emit(&prog.code, &keep, &mut code);
                Program { code, aux: prog.aux.clone(), prim_count: prog.prim_count }
            });
            let p = small.as_ref().unwrap_or(prog);
            let mut v = Vec::with_capacity((n * n * n) as usize);
            for z in 0..n {
                for y in 0..n {
                    for x in 0..n {
                        v.push(p.eval(c0 + Vec3::new(x as f32, y as f32, z as f32) * step).0);
                    }
                }
            }
            v
        });
        let mut cells = vec![[0.0f32, -1.0]; count];
        for (i, d) in centres.iter().enumerate() {
            cells[i][0] = *d;
        }
        let mut data = Vec::with_capacity(bricks.len() * (n * n * n) as usize);
        for (k, (&i, b)) in near.iter().zip(&bricks).enumerate() {
            cells[i][1] = k as f32;
            data.extend_from_slice(b);
        }
        Bricks { lo, cell: h, dims, n, cells, data }
    }

    pub fn brick_count(&self) -> usize {
        self.cells.iter().filter(|c| c[1] >= 0.0).count()
    }

    /// A lower bound of the field at `p` (as the raymarcher reads it);
    /// None where only the program can tell (inside, off the grid).
    pub fn bound(&self, p: Vec3) -> Option<f32> {
        let q = (p - self.lo) / self.cell;
        let d = Vec3::new(self.dims[0] as f32, self.dims[1] as f32, self.dims[2] as f32);
        if q.cmplt(Vec3::ZERO).any() || q.cmpge(d).any() {
            return None;
        }
        let c = q.floor();
        let i = (c.x + d.x * (c.y + d.y * c.z)) as usize;
        let [v, b] = self.cells[i];
        if b < 0.0 {
            if v <= 0.0 {
                return None;
            }
            let centre = self.lo + (c + Vec3::splat(0.5)) * self.cell;
            return Some(v - (p - centre).length());
        }
        let n = self.n as f32;
        let f = (q - c) * (n - 1.0);
        let i0 = f.floor().min(Vec3::splat(n - 2.0));
        let w = f - i0;
        let ni = self.n as usize;
        let k = b as usize * ni * ni * ni + i0.x as usize + ni * (i0.y as usize + ni * i0.z as usize);
        let s = |o: usize| self.data[k + o];
        let lerp = |a: f32, b: f32, t: f32| a + (b - a) * t;
        let x00 = lerp(s(0), s(1), w.x);
        let x10 = lerp(s(ni), s(ni + 1), w.x);
        let x01 = lerp(s(ni * ni), s(ni * ni + 1), w.x);
        let x11 = lerp(s(ni * ni + ni), s(ni * ni + ni + 1), w.x);
        let v = lerp(lerp(x00, x10, w.y), lerp(x01, x11, w.y), w.z);
        Some(v - self.cell / (n - 1.0))
    }
}

/// `f` over `items` on `threads` threads, in order.
fn par_map<T: Sync, R: Send>(items: &[T], threads: usize, f: impl Fn(&T) -> R + Sync) -> Vec<R> {
    let threads = threads.max(1).min(items.len().max(1));
    if threads == 1 {
        return items.iter().map(&f).collect();
    }
    let chunk = items.len().div_ceil(threads);
    std::thread::scope(|s| {
        let hs: Vec<_> = items.chunks(chunk).map(|c| s.spawn(|| c.iter().map(&f).collect::<Vec<R>>())).collect();
        hs.into_iter().flat_map(|h| h.join().unwrap()).collect()
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scene::*;

    fn scene() -> Scene {
        let mut s = Scene::new();
        let root = s.root;
        let mut b = Shape::new(PrimKind::Box);
        b.size = Vec3::new(20.0, 4.0, 12.0);
        b.round = 1.5;
        s.add(root, NodeSpec::shape("Plate", b));
        for i in 0..3 {
            let mut c = Shape::new(PrimKind::Cylinder);
            c.size = Vec3::new(2.5, 6.0, 0.0);
            s.add(root, NodeSpec::shape("Hole", c).at(Vec3::new(-12.0 + i as f32 * 12.0, 0.0, 0.0)).mode(CombineMode::Carve).blend(0.6));
        }
        let mut ball = Shape::new(PrimKind::Sphere);
        ball.size = Vec3::splat(5.0);
        s.add(root, NodeSpec::shape("Ball", ball).at(Vec3::new(0.0, 6.0, 6.0)).blend(2.0));
        s
    }

    /// The grid never says the surface is further than it is (by more than
    /// a little of a sample step), and it has bricks near the surface only.
    #[test]
    fn bricks_bound_the_field() {
        let s = scene();
        let prog = crate::compile(&s);
        let (lo, hi) = s.bounds();
        let (lo, hi) = (lo - Vec3::splat(2.0), hi + Vec3::splat(2.0));
        let g = Bricks::build(&prog, lo, hi, 24, 30000, 4);
        let cells = g.cells.len();
        let bricks = g.brick_count();
        assert!(bricks > 50 && bricks < cells, "{bricks} bricks of {cells} cells");
        let step = g.cell / (g.n - 1) as f32;
        let mut seed = 11u32;
        let mut rnd = move || {
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            seed as f32 / u32::MAX as f32
        };
        let (mut read, mut worst) = (0, f32::MIN);
        for _ in 0..20000 {
            let p = lo + (hi - lo) * Vec3::new(rnd(), rnd(), rnd());
            let d = prog.eval(p).0;
            if let Some(b) = g.bound(p) {
                read += 1;
                worst = worst.max(b - d);
                assert!(b <= d + 0.3 * step, "at {p}: bound {b} past the field {d} (step {step})");
            }
        }
        assert!(read > 15000, "only {read} points read on the grid");
        eprintln!("cells {cells}, bricks {bricks}, worst over {worst} (step {step})");
    }
}
