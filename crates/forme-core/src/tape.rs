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
    Empty,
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
        let code = &prog.code;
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
                OP_EMPTY => stack.push(Expr::Empty),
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
                        let Some(h) = prog.aux.get(row) else { break };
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
}

/// The expression written; false when it folds to nothing (nothing written).
fn emit(e: &Expr, code: &[[f32; 4]], keep: &dyn Fn(usize) -> bool, out: &mut Vec<[f32; 4]>) -> bool {
    match e {
        Expr::Empty => false,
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
        Expr::Empty => true,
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
