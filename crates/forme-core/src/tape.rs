//! The program as an expression over its shapes, so that a piece of space
//! can run a shorter one: Keeter's tape simplification (« Massively Parallel
//! Rendering of Complex Closed-Form Implicit Surfaces », 2020; Fidget), with
//! each shape's box in place of interval arithmetic. The raymarcher cuts the
//! screen in tiles; a tile whose rays miss a shape's box (grown by its blend)
//! runs the program without that shape.
//!
//! A shape left out is the empty set, then the expression is folded:
//! `a ∪ ∅ = a`, `∅ ∪ b = b`, `a − ∅ = a`, `∅ − b = ∅`, `a ∩ ∅ = ∅`; a groove
//! or a tongue of nothing is `a`, in nothing is nothing. Those are exactly
//! what the interpreter gives with EMPTY_DIST in place of the shape (its
//! blends and chamfers vanish when one side is that far), so the shorter
//! program gives the same distances wherever the shapes left out are out of
//! reach.

use crate::program::{Program, INSTR_WORDS, OP_AFFINE, OP_BOUND, OP_COMBINE, OP_EMPTY, OP_END, OP_LINEAR, OP_MIRROR, OP_PRIM, OP_RADIAL, OP_RESET};
use glam::Vec3;

/// A shape the program can leave out: its box in the scene (every copy of
/// its repeats and mirrors), how far its combine reaches past it, its mode.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Bound {
    pub lo: Vec3,
    pub hi: Vec3,
    pub pad: f32,
    pub mode: u32,
}

#[derive(Clone, Debug)]
enum Expr {
    /// EMPTY at row `at`
    Empty { at: usize },
    /// instructions `start..end` (vec4 rows); `bound`: its place in `bounds`
    Leaf { start: usize, end: usize, bound: Option<usize> },
    Comb { a: Box<Expr>, b: Box<Expr>, at: usize, mode: u32 },
}

#[derive(Clone, Debug)]
pub struct Tape {
    root: Expr,
    /// The shapes that can be left out, in the program's order.
    pub bounds: Vec<Bound>,
    /// The largest blend of any combine (a group's reaches its members'
    /// neighbours): added to every bound.
    pub reach: f32,
    /// A shape with no box (it is always kept): it may lie anywhere.
    pub unbounded: bool,
}

impl Tape {
    /// The program read as an expression; None when it is not one (a stack
    /// left with more or less than one value).
    pub fn parse(prog: &Program) -> Option<Tape> {
        Tape::parse_rows(&prog.code, &prog.aux)
    }

    /// `parse` of a program's rows (a pruned copy reading `aux`).
    pub fn parse_rows(code: &[[f32; 4]], aux: &[[f32; 4]]) -> Option<Tape> {
        let mut stack: Vec<Expr> = vec![];
        let mut bounds = vec![];
        let mut reach = 0.0f32;
        let mut pending: Option<usize> = None;
        let mut unbounded = false;
        let mut pc = 0;
        while pc + INSTR_WORDS <= code.len() {
            let w = &code[pc..pc + INSTR_WORDS];
            let op = w[0][0] as u32;
            match op {
                OP_END => break,
                OP_EMPTY => stack.push(Expr::Empty { at: pc }),
                OP_BOUND => {
                    let end = pc + (w[0][3] as usize + 1) * INSTR_WORDS;
                    if end > code.len() || pending.is_some() {
                        return None;
                    }
                    let (lo, hi) = (Vec3::new(w[2][0], w[2][1], w[2][2]), Vec3::new(w[3][0], w[3][1], w[3][2]));
                    // a program from before the boxes: its sphere
                    let (lo, hi) = if lo == Vec3::ZERO && hi == Vec3::ZERO {
                        let c = Vec3::new(w[1][0], w[1][1], w[1][2]);
                        (c - Vec3::splat(w[1][3]), c + Vec3::splat(w[1][3]))
                    } else {
                        (lo, hi)
                    };
                    stack.push(Expr::Leaf { start: pc, end, bound: Some(bounds.len()) });
                    bounds.push(Bound { lo, hi, pad: w[0][2].max(0.0), mode: w[0][1] as u32 });
                    pc = end;
                    continue;
                }
                OP_RESET | OP_AFFINE | OP_RADIAL | OP_LINEAR | OP_MIRROR => {
                    pending.get_or_insert(pc);
                }
                OP_PRIM => {
                    let start = pending.take().unwrap_or(pc);
                    unbounded = true;
                    stack.push(Expr::Leaf { start, end: pc + INSTR_WORDS, bound: None });
                }
                OP_COMBINE => {
                    let b = stack.pop()?;
                    let a = stack.pop()?;
                    reach = reach.max(w[0][2].max(0.0));
                    // local junction fillets: their radius
                    let (first, n) = (w[2][0] as usize, w[2][1] as usize);
                    let mut row = first;
                    for _ in 0..n {
                        let Some(h) = aux.get(row) else { break };
                        reach = reach.max(h[0]);
                        row += 1 + h[1] as usize;
                    }
                    stack.push(Expr::Comb { a: Box::new(a), b: Box::new(b), at: pc, mode: w[0][1] as u32 });
                }
                _ => return None,
            }
            pc += INSTR_WORDS;
        }
        if stack.len() != 1 || pending.is_some() {
            return None;
        }
        Some(Tape { root: stack.pop().unwrap(), bounds, reach, unbounded })
    }

    /// Writes the program with the shapes `keep` refuses left out, ended by
    /// END, after what `out` holds (the rows of `code`, the program parsed).
    pub fn emit(&self, code: &[[f32; 4]], keep: &dyn Fn(usize) -> bool, out: &mut Vec<[f32; 4]>) {
        if !emit(&self.root, code, keep, out) {
            out.extend_from_slice(&[[OP_EMPTY as f32, 0.0, 0.0, 0.0], [0.0; 4], [0.0; 4], [0.0; 4]]);
        }
        out.extend_from_slice(&[[OP_END as f32, 0.0, 0.0, 0.0], [0.0; 4], [0.0; 4], [0.0; 4]]);
    }

    /// Whether the program with those shapes left out is empty everywhere.
    pub fn is_empty(&self, keep: &dyn Fn(usize) -> bool) -> bool {
        empty(&self.root, keep)
    }

    /// Whether shape `k` can shape the field in the box `lo..hi` grown by
    /// `grow` (its own box grown by its reach meets it).
    pub fn reaches(&self, k: usize, lo: Vec3, hi: Vec3, grow: f32) -> bool {
        let b = &self.bounds[k];
        let g = Vec3::splat(b.pad + self.reach + 0.5 + grow);
        (b.lo - g).cmple(hi).all() && (b.hi + g).cmpge(lo).all()
    }

    /// The program without the shapes that cannot reach the box `lo..hi`
    /// grown by `grow`: the same field there (to `grow` from it).
    pub fn pruned(&self, code: &[[f32; 4]], lo: Vec3, hi: Vec3, grow: f32) -> Vec<[f32; 4]> {
        let mut out = vec![];
        self.emit(code, &|k| self.reaches(k, lo, hi, grow), &mut out);
        out
    }
}

/// One link of a chain: rows `start..end` (a shape and the combine that
/// folds it onto what comes before), the shape it can leave out (None:
/// always run), its combine's mode.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Link {
    pub start: usize,
    pub end: usize,
    pub bound: Option<usize>,
    pub mode: u32,
}

impl Expr {
    fn start(&self) -> usize {
        match self {
            Expr::Empty { at } => *at,
            Expr::Leaf { start, .. } => *start,
            Expr::Comb { a, .. } => a.start(),
        }
    }
}

impl Tape {
    /// The program as a chain: nothing (or a first shape), then each link
    /// combined in turn onto what the ones before made, as an SDF object's
    /// scene compiles (its shapes in order). Run in turn on one stack begun
    /// with the empty set, the links give the program. None when the
    /// program is no such chain.
    pub fn chain(&self) -> Option<Vec<Link>> {
        let mut links = vec![];
        let mut e = &self.root;
        loop {
            match e {
                Expr::Comb { a, b, at, mode } => {
                    let bound = match **b {
                        Expr::Leaf { bound, .. } => bound,
                        _ => None,
                    };
                    links.push(Link { start: b.start(), end: at + INSTR_WORDS, bound, mode: *mode });
                    e = a;
                }
                Expr::Leaf { start, end, bound } => {
                    links.push(Link { start: *start, end: *end, bound: *bound, mode: 0 });
                    break;
                }
                Expr::Empty { .. } => break,
            }
        }
        links.reverse();
        Some(links)
    }
}

/// A big object's program cut by a grid of regions over its box (the
/// raymarcher's, in the scene's space; made once per program, not per
/// view): each region keeps the links of the chain whose shapes can reach
/// it, so a ray runs only the shapes round where it is. A region's links
/// give the whole program's field wherever that is below `margin` (the
/// shapes left out are further than that), so the field read there is
/// taken no higher than `margin`; a region no shape reaches gives a lower
/// bound of the field instead (how far the nearest reached region is).
#[derive(Clone, Debug)]
pub struct Regions {
    pub lo: Vec3,
    pub side: f32,
    pub dims: [u32; 3],
    pub margin: f32,
    /// Per region `[first, count]` (`first`: where its list starts in these
    /// words; count 0: no link, `first` the bits of the field's lower bound
    /// there), then the lists (link indices, in the chain's order), then
    /// each link's `[start, end]` rows from `links_at`.
    pub words: Vec<u32>,
    pub links_at: u32,
    pub links: Vec<Link>,
}

/// Regions along an object's longest side: about 4 ∛(its shapes), 8 to 64.
pub fn region_cells(links: usize) -> u32 {
    ((links as f32).cbrt() * 4.0).round().clamp(8.0, 64.0) as u32
}

impl Regions {
    /// The regions of `tape`'s chain over the box `lo..hi`, `cells` along
    /// its longest side; None when the program is no chain.
    pub fn build(tape: &Tape, lo: Vec3, hi: Vec3, cells: u32) -> Option<Regions> {
        let links = tape.chain()?;
        let size = (hi - lo).max(Vec3::splat(1e-3));
        let side = size.max_element() / cells.max(1) as f32;
        let dims = [(size.x / side).ceil().max(1.0) as u32, (size.y / side).ceil().max(1.0) as u32, (size.z / side).ceil().max(1.0) as u32];
        let margin = side;
        let nr = (dims[0] * dims[1] * dims[2]) as usize;
        let at = |i: u32, j: u32, k: u32| ((k * dims[1] + j) * dims[0] + i) as usize;
        // the regions a shape's box, grown by its reach and the margin, meets
        let cover = |b: usize| -> Option<([u32; 3], [u32; 3])> {
            let bd = &tape.bounds[b];
            let g = Vec3::splat(bd.pad + tape.reach + 0.5 + margin);
            let (a, z) = ((bd.lo - g - lo) / side, (bd.hi + g - lo) / side);
            let mut r0 = [0u32; 3];
            let mut r1 = [0u32; 3];
            for d in 0..3 {
                if z[d] < 0.0 || a[d] >= dims[d] as f32 {
                    return None;
                }
                r0[d] = a[d].floor().max(0.0) as u32;
                r1[d] = (z[d].floor() as u32).min(dims[d] - 1);
            }
            Some((r0, r1))
        };
        let covers: Vec<Option<Option<([u32; 3], [u32; 3])>>> = links.iter().map(|l| l.bound.map(cover)).collect();
        // an intersect leaves nothing where it does not reach: the links
        // before it are dropped there
        let mut cleared = vec![-1i32; nr];
        for (li, l) in links.iter().enumerate() {
            if l.mode != 2 {
                continue;
            }
            let Some(c) = covers[li] else { continue };
            for k in 0..dims[2] {
                for j in 0..dims[1] {
                    for i in 0..dims[0] {
                        let inside = c.map(|(r0, r1)| i >= r0[0] && i <= r1[0] && j >= r0[1] && j <= r1[1] && k >= r0[2] && k <= r1[2]).unwrap_or(false);
                        if !inside {
                            cleared[at(i, j, k)] = li as i32;
                        }
                    }
                }
            }
        }
        let mut count = vec![0u32; nr];
        let mut touched = vec![false; nr];
        let each = |li: usize, f: &mut dyn FnMut(usize)| match covers[li] {
            None => (0..nr).for_each(&mut *f),
            Some(None) => {}
            Some(Some((r0, r1))) => {
                for k in r0[2]..=r1[2] {
                    for j in r0[1]..=r1[1] {
                        for i in r0[0]..=r1[0] {
                            f(at(i, j, k));
                        }
                    }
                }
            }
        };
        for li in 0..links.len() {
            each(li, &mut |r| {
                touched[r] = true;
                if li as i32 > cleared[r] {
                    count[r] += 1;
                }
            });
        }
        let mut words = vec![0u32; nr * 2];
        let mut fill = vec![0u32; nr];
        let mut next = (nr * 2) as u32;
        for r in 0..nr {
            words[r * 2] = next;
            words[r * 2 + 1] = count[r];
            fill[r] = next;
            next += count[r];
        }
        words.resize(next as usize, 0);
        for li in 0..links.len() {
            each(li, &mut |r| {
                if li as i32 > cleared[r] {
                    words[fill[r] as usize] = li as u32;
                    fill[r] += 1;
                }
            });
        }
        // the regions no link reaches: how far the nearest reached one is
        // (in regions, any way round), a lower bound of the field there
        let far = chessboard(&touched, dims);
        for r in 0..nr {
            if count[r] == 0 {
                let k = far[r];
                let free = if k == u32::MAX { 1.0e4 } else { margin + k.saturating_sub(1) as f32 * side };
                words[r * 2] = free.to_bits();
            }
        }
        let links_at = words.len() as u32;
        for l in &links {
            words.push(l.start as u32);
            words.push(l.end as u32);
        }
        Some(Regions { lo, side, dims, margin, words, links_at, links })
    }

    /// The region a point is in (the nearest one off the grid).
    pub fn region_of(&self, p: Vec3) -> usize {
        let q = (p - self.lo) / self.side;
        let c = |d: usize| (q[d].floor().max(0.0) as u32).min(self.dims[d] - 1);
        ((c(2) * self.dims[1] + c(1)) * self.dims[0] + c(0)) as usize
    }

    /// The field at `p` as the raymarcher reads it there (`run_at`): its
    /// region's links, no higher than the margin; a region with none, its
    /// lower bound.
    pub fn eval(&self, prog: &Program, p: Vec3) -> (f32, u32) {
        let r = self.region_of(p);
        let (first, n) = (self.words[r * 2], self.words[r * 2 + 1]);
        if n == 0 {
            return (f32::from_bits(first), 0);
        }
        let segs: Vec<(usize, usize)> = self.words[first as usize..(first + n) as usize].iter().map(|&li| (self.links[li as usize].start, self.links[li as usize].end)).collect();
        let (d, m) = prog.eval_links(&segs, p);
        (d.min(self.margin), m)
    }

    /// How many regions keep links, and the most one keeps.
    pub fn stats(&self) -> (usize, usize, usize) {
        let nr = (self.dims[0] * self.dims[1] * self.dims[2]) as usize;
        let mut kept = 0;
        let mut most = 0;
        let mut all = 0;
        for r in 0..nr {
            let n = self.words[r * 2 + 1] as usize;
            if n > 0 {
                kept += 1;
                all += n;
            }
            most = most.max(n);
        }
        (kept, most, all)
    }

    /// The boxes (scene space) of the blocks of `b`³ regions holding a
    /// region with links: what the view's tiles project.
    pub fn boxes(&self, b: u32) -> Vec<(Vec3, Vec3)> {
        let bd = [self.dims[0].div_ceil(b), self.dims[1].div_ceil(b), self.dims[2].div_ceil(b)];
        let mut out = vec![];
        for bk in 0..bd[2] {
            for bj in 0..bd[1] {
                for bi in 0..bd[0] {
                    let mut lo = [u32::MAX; 3];
                    let mut hi = [0u32; 3];
                    for k in bk * b..((bk + 1) * b).min(self.dims[2]) {
                        for j in bj * b..((bj + 1) * b).min(self.dims[1]) {
                            for i in bi * b..((bi + 1) * b).min(self.dims[0]) {
                                let r = ((k * self.dims[1] + j) * self.dims[0] + i) as usize;
                                if self.words[r * 2 + 1] > 0 {
                                    for (d, v) in [i, j, k].into_iter().enumerate() {
                                        lo[d] = lo[d].min(v);
                                        hi[d] = hi[d].max(v + 1);
                                    }
                                }
                            }
                        }
                    }
                    if lo[0] != u32::MAX {
                        let a = self.lo + Vec3::new(lo[0] as f32, lo[1] as f32, lo[2] as f32) * self.side;
                        let z = self.lo + Vec3::new(hi[0] as f32, hi[1] as f32, hi[2] as f32) * self.side;
                        out.push((a, z));
                    }
                }
            }
        }
        out
    }
}

/// Per cell of a grid, how many cells away (any way round, diagonals one)
/// the nearest marked one is; u32::MAX when none is.
fn chessboard(marked: &[bool], dims: [u32; 3]) -> Vec<u32> {
    let mut d = vec![u32::MAX; marked.len()];
    let mut queue = std::collections::VecDeque::new();
    for (r, &m) in marked.iter().enumerate() {
        if m {
            d[r] = 0;
            queue.push_back(r);
        }
    }
    let (nx, ny, nz) = (dims[0] as i64, dims[1] as i64, dims[2] as i64);
    while let Some(r) = queue.pop_front() {
        let (i, j, k) = ((r as i64) % nx, (r as i64 / nx) % ny, r as i64 / (nx * ny));
        for dk in -1..=1 {
            for dj in -1..=1 {
                for di in -1..=1 {
                    let (a, b, c) = (i + di, j + dj, k + dk);
                    if a < 0 || b < 0 || c < 0 || a >= nx || b >= ny || c >= nz {
                        continue;
                    }
                    let q = ((c * ny + b) * nx + a) as usize;
                    if d[q] == u32::MAX {
                        d[q] = d[r] + 1;
                        queue.push_back(q);
                    }
                }
            }
        }
    }
    d
}

/// A program cut for each box of a grid (`dims` boxes of side `side` from
/// `lo`): per box the program without the shapes that cannot reach it
/// grown by `grow`, so that each box runs only its neighbourhood's shapes
/// (Keeter's pruning, on the CPU). Made in two levels: groups of 4³ boxes
/// first, then each box from its group's shorter program. None when the
/// program is not read as an expression (run the whole one).
pub fn pruned_grid(prog: &Program, lo: Vec3, side: f32, dims: [usize; 3], grow: f32) -> Option<Vec<Vec<[f32; 4]>>> {
    let tape = Tape::parse(prog)?;
    const G: usize = 4;
    let gd = [dims[0].div_ceil(G), dims[1].div_ceil(G), dims[2].div_ceil(G)];
    let boxes = dims[0] * dims[1] * dims[2];
    let mut out: Vec<Vec<[f32; 4]>> = vec![vec![]; boxes];
    let groups: Vec<(usize, usize, usize)> = (0..gd[2]).flat_map(|k| (0..gd[1]).flat_map(move |j| (0..gd[0]).map(move |i| (i, j, k)))).collect();
    let made = crate::mesh::par_map_from(groups.len(), 2, |gi| {
        let (gi_, gj, gk) = groups[gi];
        let glo = lo + Vec3::new((gi_ * G) as f32, (gj * G) as f32, (gk * G) as f32) * side;
        let ghi = lo + Vec3::new(((gi_ + 1) * G).min(dims[0]) as f32, ((gj + 1) * G).min(dims[1]) as f32, ((gk + 1) * G).min(dims[2]) as f32) * side;
        let gcode = tape.pruned(&prog.code, glo, ghi, grow);
        let sub = Tape::parse_rows(&gcode, &prog.aux);
        let mut mine = vec![];
        for k in gk * G..((gk + 1) * G).min(dims[2]) {
            for j in gj * G..((gj + 1) * G).min(dims[1]) {
                for i in gi_ * G..((gi_ + 1) * G).min(dims[0]) {
                    let blo = lo + Vec3::new(i as f32, j as f32, k as f32) * side;
                    let bhi = blo + Vec3::splat(side);
                    let code = match &sub {
                        Some(t) => t.pruned(&gcode, blo, bhi, grow),
                        None => gcode.clone(),
                    };
                    mine.push(((k * dims[1] + j) * dims[0] + i, code));
                }
            }
        }
        mine
    });
    for group in made {
        for (i, code) in group {
            out[i] = code;
        }
    }
    Some(out)
}

/// The expression written; false when it folds to nothing (nothing written).
fn emit(e: &Expr, code: &[[f32; 4]], keep: &dyn Fn(usize) -> bool, out: &mut Vec<[f32; 4]>) -> bool {
    match e {
        Expr::Empty { .. } => false,
        Expr::Leaf { bound: Some(i), .. } if !keep(*i) => false,
        Expr::Leaf { start, end, .. } => {
            out.extend_from_slice(&code[*start..*end]);
            true
        }
        Expr::Comb { a, b, at, mode } => {
            let from = out.len();
            let ea = emit(a, code, keep, out);
            let eb = emit(b, code, keep, out);
            match (ea, eb) {
                (true, true) => {
                    out.extend_from_slice(&code[*at..*at + INSTR_WORDS]);
                    true
                }
                // a ∩ ∅ = ∅; a ∪ ∅, a − ∅, a groove or tongue of nothing = a
                (true, false) if *mode == 2 => {
                    out.truncate(from);
                    false
                }
                (true, false) => true,
                // ∅ ∪ b = b; ∅ − b, ∅ ∩ b, a groove in nothing = ∅
                (false, true) if *mode == 0 => true,
                (false, true) => {
                    out.truncate(from);
                    false
                }
                (false, false) => false,
            }
        }
    }
}

fn empty(e: &Expr, keep: &dyn Fn(usize) -> bool) -> bool {
    match e {
        Expr::Empty { .. } => true,
        Expr::Leaf { bound: Some(i), .. } => !keep(*i),
        Expr::Leaf { .. } => false,
        Expr::Comb { a, b, mode, .. } => {
            let (ea, eb) = (empty(a, keep), empty(b, keep));
            match (ea, eb) {
                (false, false) => false,
                (false, true) => *mode == 2,
                (true, false) => *mode != 0,
                (true, true) => true,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scene::*;
    use glam::Vec3;

    fn shape(k: PrimKind, size: Vec3) -> Shape {
        let mut s = Shape::new(k);
        s.size = size;
        s
    }

    /// A plate with holes, bosses, a groove, a group and an intersect.
    fn scene() -> Scene {
        let mut s = Scene::new();
        let root = s.root;
        s.add(root, NodeSpec::shape("Plate", shape(PrimKind::Box, Vec3::new(40.0, 3.0, 25.0))));
        for i in 0..4 {
            let x = -30.0 + i as f32 * 20.0;
            s.add(root, NodeSpec::shape("Hole", shape(PrimKind::Cylinder, Vec3::new(3.0, 6.0, 0.0))).at(Vec3::new(x, 0.0, -12.0)).mode(CombineMode::Carve).blend(0.8));
            s.add(root, NodeSpec::shape("Boss", shape(PrimKind::Cylinder, Vec3::new(4.0, 5.0, 0.0))).at(Vec3::new(x, 6.0, 10.0)).blend(1.5));
        }
        let g = s.add(root, NodeSpec::group("Group", true).at(Vec3::new(0.0, 8.0, -5.0)).blend(2.0));
        s.add(g, NodeSpec::shape("Ball", shape(PrimKind::Sphere, Vec3::splat(6.0))));
        s.add(g, NodeSpec::shape("Cut", shape(PrimKind::Box, Vec3::splat(4.0))).at(Vec3::new(5.0, 0.0, 0.0)).mode(CombineMode::Carve));
        s.add(g, NodeSpec::shape("Keep", shape(PrimKind::Box, Vec3::new(5.5, 9.0, 9.0))).mode(CombineMode::Intersect));
        s.add(root, NodeSpec::shape("Groove", shape(PrimKind::Box, Vec3::new(30.0, 1.0, 1.0))).at(Vec3::new(0.0, 3.0, 0.0)).mode(CombineMode::Groove));
        let mut rep = NodeSpec::shape("Rivet", shape(PrimKind::Sphere, Vec3::splat(1.5))).at(Vec3::new(-35.0, 3.0, 20.0));
        rep.repeat = Repeat::Linear { count: 4, step: Vec3::new(5.0, 0.0, 0.0) };
        s.add(root, rep);
        s
    }

    fn overlaps(b: &Bound, reach: f32, lo: Vec3, hi: Vec3) -> bool {
        let g = Vec3::splat(b.pad + reach + 0.5);
        (b.lo - g).cmple(hi).all() && (b.hi + g).cmpge(lo).all()
    }

    /// In a box, the program with the shapes out of reach left out gives
    /// the same distance and material as the whole one, or no surface at
    /// all where an intersect is left out.
    #[test]
    fn pruned_programs_agree_in_their_region() {
        let s = scene();
        let prog = crate::compile(&s);
        let tape = Tape::parse(&prog).expect("an expression");
        assert!(tape.bounds.len() >= 12, "{} bounds", tape.bounds.len());
        let mut seed = 7u32;
        let mut rnd = move || {
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            (seed as f32 / u32::MAX as f32) * 2.0 - 1.0
        };
        let mut shorter = 0;
        for _ in 0..200 {
            let c = Vec3::new(rnd() * 45.0, rnd() * 15.0, rnd() * 30.0);
            let h = Vec3::new(rnd().abs(), rnd().abs(), rnd().abs()) * 8.0 + Vec3::splat(0.5);
            let (lo, hi) = (c - h, c + h);
            let keep = |i: usize| overlaps(&tape.bounds[i], tape.reach, lo, hi);
            let mut code = vec![];
            tape.emit(&prog.code, &keep, &mut code);
            if code.len() < prog.code.len() {
                shorter += 1;
            }
            let small = Program { code, aux: prog.aux.clone(), prim_count: prog.prim_count };
            for _ in 0..40 {
                let p = c + Vec3::new(rnd(), rnd(), rnd()) * h;
                let (d0, m0) = prog.eval(p);
                let (d1, m1) = small.eval(p);
                if d1 > 1e4 && tape.is_empty(&keep) {
                    assert!(d0 > -1e-3, "a surface in a region said empty at {p}: {d0}");
                    continue;
                }
                // the same value, or both clearly on one side: the same surface
                assert!((d0 - d1).abs() < 1e-3 || (d0 > 0.5 && d1 > 0.5) || (d0 < -0.5 && d1 < -0.5), "at {p}: whole {d0} / pruned {d1}");
                if d0 < 0.5 {
                    assert_eq!(m0, m1, "material at {p}");
                }
            }
        }
        assert!(shorter > 100, "only {shorter} shorter programs");
    }

    /// The regions give the whole program's surface (the same field and
    /// material on it, the same side everywhere), its field near the
    /// surface where the shapes' fields are exact (the plate), and no more
    /// than their distance in a region no shape reaches: on the test plate,
    /// the tank, and a scene with an intersect at the top.
    #[test]
    fn regions_agree_with_the_whole_program() {
        let mut cut = crate::demo::tank(150);
        let root = cut.root;
        cut.add(root, NodeSpec::shape("Keep", shape(PrimKind::Box, Vec3::new(260.0, 300.0, 400.0))).at(Vec3::new(80.0, -20.0, 0.0)).mode(CombineMode::Intersect).blend(2.0));
        cut.add(root, NodeSpec::shape("After", shape(PrimKind::Sphere, Vec3::splat(30.0))).at(Vec3::new(-250.0, 150.0, 0.0)));
        let mut seed = 11u32;
        let mut rnd = move || {
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            seed as f32 / u32::MAX as f32
        };
        for (name, s) in [("plate", scene()), ("tank", crate::demo::tank(400)), ("cut", cut)] {
            let prog = crate::compile(&s);
            let tape = Tape::parse(&prog).expect("an expression");
            let (lo, hi) = s.bounds();
            let (lo, hi) = (lo - Vec3::splat(2.0), hi + Vec3::splat(2.0));
            for cells in [8, 20, 48] {
                let reg = Regions::build(&tape, lo, hi, cells).expect("a chain");
                let (kept, most, _) = reg.stats();
                assert!(kept > 0 && most < reg.links.len().max(2), "{name} {cells}: {kept} regions, {most} links at most");
                let mut on = 0;
                for i in 0..6000 {
                    let mut p = lo + (hi - lo) * Vec3::new(rnd(), rnd(), rnd());
                    // a third by the surface, a third on it
                    if i % 3 > 0 {
                        for _ in 0..4 {
                            let d = prog.dist(p);
                            if d.abs() > 60.0 {
                                break;
                            }
                            p -= prog.normal(p, 0.01) * d;
                        }
                        let band = if i % 3 == 1 { reg.margin } else { 0.08 };
                        p += prog.normal(p, 0.01) * (rnd() - 0.5) * band;
                    }
                    let (w, mw) = prog.eval(p);
                    let (r, mr) = reg.eval(&prog, p);
                    if w.abs() < 0.04 {
                        on += 1;
                        assert!((r - w).abs() < 1e-3, "{name} {cells}: on the surface at {p}: whole {w} / regions {r}");
                        assert_eq!(mw, mr, "{name} {cells}: material at {p}");
                    }
                    if name == "plate" && w.abs() < reg.margin * 0.5 {
                        assert!((r - w).abs() < 1e-3 || (r < -0.5 && w < -0.5), "{name} {cells}: at {p} whole {w} / regions {r}");
                    }
                    if w > 1e-2 {
                        assert!(r > 0.0, "{name} {cells}: at {p} whole {w} / regions {r}");
                    }
                    if w < -1e-2 {
                        assert!(r < 0.0, "{name} {cells}: at {p} whole {w} / regions {r}");
                    }
                    let ri = reg.region_of(p);
                    // no more than the field, or than the margin the shapes
                    // left out are further than (one may read lower than its
                    // distance, a hull past its corner)
                    if w > 1e-2 && reg.words[ri * 2 + 1] > 0 {
                        assert!(r <= w.max(reg.margin) + 1e-3, "{name} {cells}: at {p} whole {w} / regions {r}");
                    }
                    if reg.words[ri * 2 + 1] == 0 {
                        // no link: a bound of the distance to every shape's
                        // box (the surface lies in them), not of the field;
                        // or an intersect that does not reach it left nothing
                        // (the field, at least the margin)
                        let away = tape.bounds.iter().map(|b| {
                            let g = Vec3::splat(b.pad + tape.reach + 0.5);
                            (b.lo - g - p).max(p - b.hi - g).max(Vec3::ZERO).length()
                        });
                        let away = away.fold(f32::MAX, f32::min);
                        assert!(w > 0.0 && r >= reg.margin && r <= away.max(w) + 1e-3, "{name} {cells}: at {p} whole {w} / free {r}, shapes {away} away");
                    }
                }
                assert!(on > 300, "{name} {cells}: only {on} points on the surface");
            }
        }
    }

    #[test]
    fn nothing_kept_is_empty() {
        let s = scene();
        let prog = crate::compile(&s);
        let tape = Tape::parse(&prog).unwrap();
        let mut code = vec![];
        tape.emit(&prog.code, &|_| false, &mut code);
        let small = Program { code, aux: prog.aux.clone(), prim_count: 0 };
        assert!(tape.is_empty(&|_| false));
        assert!(small.eval(Vec3::ZERO).0 > 1e4);
        let mut all = vec![];
        tape.emit(&prog.code, &|_| true, &mut all);
        let whole = Program { code: all, aux: prog.aux.clone(), prim_count: prog.prim_count };
        for p in [Vec3::ZERO, Vec3::new(10.0, 4.0, 3.0), Vec3::new(-31.0, 1.0, -12.0)] {
            assert_eq!(prog.eval(p), whole.eval(p));
        }
    }
}
