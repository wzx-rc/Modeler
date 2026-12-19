//! Compiles the shape tree into a flat bytecode that both the GPU shader and
//! the CPU interpreter run. One instruction = 4 × vec4<f32> (16 floats).
//!
//! The machine has a point register `p` (with a distance scale `sc`) and a small
//! stack of (distance, material) pairs. Each primitive resets `p` to the world
//! point, replays its chain of domain operations (repeat, mirror, inverse
//! transform) from the root, evaluates its SDF and pushes the result; COMBINE
//! pops two results and pushes their combination.

use crate::scene::*;
use glam::{Mat3, Vec2, Vec3, Vec4};

pub const OP_END: u32 = 0;
pub const OP_EMPTY: u32 = 1;
pub const OP_RESET: u32 = 2;
pub const OP_AFFINE: u32 = 3;
pub const OP_RADIAL: u32 = 4;
pub const OP_LINEAR: u32 = 5;
pub const OP_MIRROR: u32 = 6;
pub const OP_PRIM: u32 = 7;
pub const OP_COMBINE: u32 = 8;
pub const OP_BOUND: u32 = 9;

pub const INSTR_WORDS: usize = 4;
pub const STACK_SIZE: usize = 16;
pub const EMPTY_DIST: f32 = 1.0e5;

#[derive(Clone, Copy, Debug)]
enum PointOp {
    Affine { rows: [Vec4; 3], scale: f32 },
    /// `second`: evaluate the neighbouring copy instead of the nearest one
    /// (copies that overlap their sector are unioned with their neighbour).
    Radial { count: u32, axis: u32, second: bool },
    Linear { count: u32, step: Vec3, origin: Vec3, second: bool },
    /// Per axis: 0 none, 1 the space folded onto the + side, -1 onto the − side
    /// (the side the node's content is on).
    Mirror { x: f32, y: f32, z: f32 },
}

impl PointOp {
    fn is_fold(&self) -> bool {
        matches!(self, PointOp::Radial { count, .. } | PointOp::Linear { count, .. } if *count > 1)
    }
    fn with_second(self, s: bool) -> Self {
        match self {
            PointOp::Radial { count, axis, .. } => PointOp::Radial { count, axis, second: s },
            PointOp::Linear { count, step, origin, .. } => PointOp::Linear { count, step, origin, second: s },
            o => o,
        }
    }
}

/// Compiled scene: `code` = instructions, `aux` = profile points (2 per vec4).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Program {
    pub code: Vec<[f32; 4]>,
    pub aux: Vec<[f32; 4]>,
    pub prim_count: u32,
}

fn node_ops(scene: &Scene, n: &Node) -> Vec<PointOp> {
    let mut ops = vec![];
    // The mirror folds the space onto the side its content is on (a shape on
    // the − side of its plane was folded away, onto the + side where nothing
    // is). A row is mirrored whole: the fold comes before the row's, else the
    // copies were numbered from the far side and only the first had an image.
    let mirror = |ops: &mut Vec<PointOp>, towards: Vec3| {
        if n.mirror.any() {
            let side = |on: bool, v: f32| if !on { 0.0 } else if v < 0.0 { -1.0 } else { 1.0 };
            ops.push(PointOp::Mirror { x: side(n.mirror.x, towards.x), y: side(n.mirror.y, towards.y), z: side(n.mirror.z, towards.z) });
        }
    };
    let linear = matches!(n.repeat, Repeat::Linear { count, .. } if count > 1);
    if let (true, Repeat::Linear { count, step }) = (linear && n.mirror.any(), n.repeat) {
        mirror(&mut ops, scene.content_center_parent(n.id) + step * ((count - 1) as f32 * 0.5));
    }
    match n.repeat {
        Repeat::Radial { count, axis } if count > 1 => {
            // the fold keeps the sector centred on the first in-plane axis: turn
            // the space so that this sector is the one where the node is, fold,
            // turn back. The copies then start where the shape was put, at any
            // angle (« répétition propre »). Pure rotations: same bytecode for
            // the shader and both interpreters.
            let a = axis.index();
            let p = n.transform.pos;
            let (u, v) = match a {
                0 => (p.y, p.z),
                1 => (p.z, p.x),
                _ => (p.x, p.y),
            };
            let phase = if u * u + v * v > 1e-8 { v.atan2(u) } else { 0.0 };
            let ax = [Vec3::X, Vec3::Y, Vec3::Z][a as usize];
            let turn = |phi: f32| {
                let m = Mat3::from_axis_angle(ax, phi);
                PointOp::Affine {
                    rows: [
                        Vec4::new(m.x_axis.x, m.y_axis.x, m.z_axis.x, 0.0),
                        Vec4::new(m.x_axis.y, m.y_axis.y, m.z_axis.y, 0.0),
                        Vec4::new(m.x_axis.z, m.y_axis.z, m.z_axis.z, 0.0),
                    ],
                    scale: 1.0,
                }
            };
            let phased = phase.abs() > 1e-6;
            if phased {
                ops.push(turn(-phase));
            }
            ops.push(PointOp::Radial { count, axis: a, second: false });
            if phased {
                ops.push(turn(phase));
            }
        }
        Repeat::Linear { count, step } if count > 1 => ops.push(PointOp::Linear { count, step, origin: scene.content_center_parent(n.id), second: false }),
        _ => {}
    }
    if !linear && n.mirror.any() {
        mirror(&mut ops, scene.content_center_parent(n.id));
    }
    if !n.transform.is_identity() {
        let t = &n.transform;
        let s = t.scale.max(1e-4);
        let r = Mat3::from_quat(t.rot.inverse()) * (1.0 / s);
        let c = -(r * t.pos);
        // rows of r
        let rows = [
            Vec4::new(r.x_axis.x, r.y_axis.x, r.z_axis.x, c.x),
            Vec4::new(r.x_axis.y, r.y_axis.y, r.z_axis.y, c.y),
            Vec4::new(r.x_axis.z, r.y_axis.z, r.z_axis.z, c.z),
        ];
        ops.push(PointOp::Affine { rows, scale: s });
    }
    ops
}

struct Builder<'a> {
    scene: &'a Scene,
    prog: Program,
}

impl<'a> Builder<'a> {
    fn instr(&mut self, w: [[f32; 4]; 4]) {
        self.prog.code.extend_from_slice(&w);
    }

    fn op(&mut self, op: u32, a: f32, b: f32, c: f32) {
        self.instr([[op as f32, a, b, c], [0.0; 4], [0.0; 4], [0.0; 4]]);
    }

    fn point_op(&mut self, o: &PointOp) {
        match *o {
            PointOp::Affine { rows, scale } => self.instr([
                [OP_AFFINE as f32, scale, 0.0, 0.0],
                rows[0].to_array(),
                rows[1].to_array(),
                rows[2].to_array(),
            ]),
            PointOp::Radial { count, axis, second } => self.op(OP_RADIAL, count as f32, axis as f32, second as u32 as f32),
            PointOp::Linear { count, step, origin, second } => self.instr([
                [OP_LINEAR as f32, count as f32, second as u32 as f32, 0.0],
                [step.x, step.y, step.z, 0.0],
                [origin.x, origin.y, origin.z, 0.0],
                [0.0; 4],
            ]),
            PointOp::Mirror { x, y, z } => self.op(OP_MIRROR, x, y, z),
        }
    }

    fn prim(&mut self, id: NodeId, chain: &[PointOp], shape: &Shape, material: u32, combine: &Combine) {
        // copies made by folds may overlap their cell: each fold is evaluated
        // for the nearest and the neighbouring copy, and the variants unioned
        let folds: Vec<usize> = chain.iter().enumerate().filter(|(_, o)| o.is_fold()).map(|(i, _)| i).collect();
        let folds: Vec<usize> = folds.iter().rev().take(3).rev().copied().collect();
        let variants = 1usize << folds.len();
        if let Some((lo, hi)) = self.scene.shape_world_aabb(id) {
            let c = (lo + hi) * 0.5;
            let r = (hi - lo).length() * 0.5;
            let skip = variants * (2 + chain.len()) + (variants - 1);
            let pad = combine.blend.max(0.0) + combine.depth.max(0.0) + combine.width.max(0.0);
            // w2 / w3: the box itself (unused by the interpreters; the
            // raymarcher's tiles read it, `Tape`)
            self.instr([
                [OP_BOUND as f32, combine.mode.code() as f32, pad, skip as f32],
                [c.x, c.y, c.z, r],
                [lo.x, lo.y, lo.z, 0.0],
                [hi.x, hi.y, hi.z, 0.0],
            ]);
        }
        let (aux_off, aux_count, mode) = match (&shape.kind, &shape.profile) {
            (PrimKind::Profile, Some(p)) => {
                // one row per piece [a, c] (its end is the next one's a),
                // then their kinds packed four a row
                let segs = p.segments();
                let off = self.prog.aux.len();
                for sg in &segs {
                    self.prog.aux.push([sg.a.x, sg.a.y, sg.c.x, sg.c.y]);
                }
                for chunk in segs.chunks(4) {
                    let mut v = [0.0f32; 4];
                    for (k, sg) in chunk.iter().enumerate() {
                        v[k] = sg.kind.code() as f32;
                    }
                    self.prog.aux.push(v);
                }
                let mode = if p.mode == ProfileMode::Revolve { 1.0 } else { 0.0 };
                (off as f32, segs.len() as f32, mode)
            }
            (PrimKind::Poly, _) => {
                // its hull's planes, one a row
                let off = self.prog.aux.len();
                let planes = crate::poly::hull(&shape.points).map(|h| h.planes).unwrap_or_default();
                for pl in &planes {
                    self.prog.aux.push(*pl);
                }
                (off as f32, planes.len() as f32, 0.0)
            }
            _ => (0.0, 0.0, 0.0),
        };
        // per-edge fillets: radii in the aux buffer, flag in w3.w
        let n_edges = shape.edge_count();
        let (aux_off, aux_count, edge_flag) = if let Some(pl) = shape.cage_planes() {
            // a Cube's cage: its 12 radii (each clamped to what its faces
            // reach), then its 6 planes; flag 2
            let off = self.prog.aux.len() * 2;
            let r: Vec<f32> = (0..12).map(|e| {
                let r = shape.edge_radius(e);
                r.signum() * r.abs().min(crate::cage::edge_max(&pl, e))
            }).collect();
            for chunk in r.chunks(4) {
                self.prog.aux.push([chunk[0], chunk[1], chunk[2], chunk[3]]);
            }
            for p in pl {
                self.prog.aux.push(p);
            }
            (off as f32, 12.0, 2.0)
        } else if n_edges > 0 && shape.edges.len() == n_edges {
            let off = self.prog.aux.len() * 2;
            for chunk in shape.edges.chunks(4) {
                let mut v = [0.0f32; 4];
                v[..chunk.len()].copy_from_slice(chunk);
                self.prog.aux.push(v);
            }
            (off as f32, n_edges as f32, 1.0)
        } else {
            (aux_off, aux_count, 0.0)
        };
        let s = shape.size;
        for v in 0..variants {
            self.op(OP_RESET, 0.0, 0.0, 0.0);
            for (i, o) in chain.iter().enumerate() {
                let second = folds.iter().position(|&f| f == i).map(|b| v & (1 << b) != 0).unwrap_or(false);
                self.point_op(&o.with_second(second));
            }
            self.instr([
                [OP_PRIM as f32, shape.kind.code() as f32, material as f32, v as f32],
                [s.x, s.y, s.z, shape.round],
                [shape.chamfer, shape.taper, shape.shell, shape.sides.max(3) as f32],
                [aux_off, aux_count, mode, edge_flag],
            ]);
            if v > 0 {
                self.combine(&Combine { mode: CombineMode::Add, blend: 0.0, ..Default::default() });
            }
        }
        self.prog.prim_count += 1;
    }

    fn combine(&mut self, c: &Combine) {
        self.combine_zoned(c, &[]);
    }

    /// Combine with local junction fillets: the zones go in the aux buffer
    /// (per zone a header [radius, points] then the points), w2 = [first aux
    /// row, zone count].
    fn combine_zoned(&mut self, c: &Combine, zones: &[BlendZone]) {
        let kind = match c.kind {
            BlendKind::Smooth => 0.0,
            BlendKind::Chamfer => 1.0,
        };
        let zones: Vec<&BlendZone> = zones.iter().filter(|z| z.radius > 0.0 && !z.pts.is_empty()).collect();
        let start = self.prog.aux.len() as f32;
        for z in &zones {
            let n = z.pts.len().min(BlendZone::MAX_PTS);
            self.prog.aux.push([z.radius, n as f32, 0.0, 0.0]);
            for p in &z.pts[..n] {
                self.prog.aux.push([p.x, p.y, p.z, 0.0]);
            }
        }
        self.instr([
            [OP_COMBINE as f32, c.mode.code() as f32, c.blend.max(0.0), kind],
            [c.depth, c.width, 0.0, 0.0],
            [start, zones.len() as f32, 0.0, 0.0],
            [0.0; 4],
        ]);
    }

    /// Emits a node; `chain` = point ops of its ancestors.
    fn node(&mut self, id: NodeId, chain: &[PointOp], combine_override: Option<Combine>) {
        let Some(n) = self.scene.node(id) else { return };
        if !n.visible {
            return;
        }
        let mut chain2 = chain.to_vec();
        chain2.extend(node_ops(self.scene, n));
        let combine = combine_override.unwrap_or(n.combine);
        match &n.kind {
            NodeKind::Shape(shape) => {
                if shape.kind == PrimKind::Profile && shape.profile.as_ref().map(|p| p.points.len() < 3).unwrap_or(true) {
                    return;
                }
                if shape.kind == PrimKind::Poly && crate::poly::hull(&shape.points).is_none() {
                    return;
                }
                // local fillets widen the bound of the shape (their blend reaches further)
                // zones are kept in the shape's own frame (they follow it when it
                // moves): to the world here, where the blend is evaluated
                let m = self.scene.world_matrix(id);
                let world: Vec<BlendZone> = n.blend_zones.iter().map(|z| BlendZone { radius: z.radius, pts: z.pts.iter().map(|p| m.transform_point3(*p)).collect() }).collect();
                let zones: &[BlendZone] = if combine_override.is_none() { &world } else { &[] };
                let zmax = zones.iter().map(|z| z.radius).fold(0.0f32, f32::max);
                let bound = Combine { blend: combine.blend.max(zmax), ..combine };
                self.prim(id, &chain2, shape, n.material, &bound);
                self.combine_zoned(&combine, zones);
            }
            NodeKind::Group { children, combined } => {
                if *combined || combine_override.is_some() {
                    self.op(OP_EMPTY, 0.0, 0.0, 0.0);
                    for c in children {
                        self.node(*c, &chain2, None);
                    }
                    self.combine(&combine);
                } else {
                    for c in children {
                        self.node(*c, &chain2, None);
                    }
                }
            }
        }
    }
}

fn ancestor_chain(scene: &Scene, id: NodeId) -> Vec<PointOp> {
    let mut chain = vec![];
    for a in scene.ancestors(id) {
        chain.extend(node_ops(scene, &scene.nodes[&a]));
    }
    chain
}

/// Compiles the whole scene.
pub fn compile(scene: &Scene) -> Program {
    let mut b = Builder { scene, prog: Program::default() };
    b.op(OP_EMPTY, 0.0, 0.0, 0.0);
    if let Some(root) = scene.node(scene.root) {
        let mut chain = vec![];
        chain.extend(node_ops(scene, root));
        for c in root.children().to_vec() {
            b.node(c, &chain, None);
        }
    }
    b.op(OP_END, 0.0, 0.0, 0.0);
    b.prog
}

/// Compiles a single node (with its ancestors' placement) as a standalone
/// volume, used to highlight the selection and to show cutters as ghosts.
pub fn compile_single(scene: &Scene, id: NodeId) -> Program {
    compile_set(scene, &[id])
}

/// Union of several nodes, each as `compile_single` places it (the
/// highlight of a multiple selection).
pub fn compile_set(scene: &Scene, ids: &[NodeId]) -> Program {
    let mut b = Builder { scene, prog: Program::default() };
    b.op(OP_EMPTY, 0.0, 0.0, 0.0);
    for &id in ids {
        let mut chain = ancestor_chain(scene, id);
        if let Some(root) = scene.node(scene.root) {
            let mut c = node_ops(scene, root);
            c.extend(chain);
            chain = c;
        }
        if let Some(n) = scene.node(id) {
            if n.visible {
                let add = Combine { mode: CombineMode::Add, blend: 0.0, ..n.combine };
                b.node(id, &chain, Some(add));
            }
        }
    }
    b.op(OP_END, 0.0, 0.0, 0.0);
    b.prog
}

// ---------------------------------------------------------------------------
// CPU interpreter (mirrors shaders/sdf.wgsl exactly)
// ---------------------------------------------------------------------------

const SQRT1_2: f32 = std::f32::consts::FRAC_1_SQRT_2;

#[inline]
fn vmax(v: Vec3) -> f32 {
    v.x.max(v.y).max(v.z)
}

#[inline]
fn extrude(d2: f32, h: f32) -> f32 {
    let w = Vec2::new(d2, h);
    w.x.max(w.y).min(0.0) + w.max(Vec2::ZERO).length()
}

/// Distance to the segment a b, squared.
#[inline]
fn seg_d2(p: Vec2, a: Vec2, b: Vec2) -> f32 {
    let (e, w) = (b - a, p - a);
    let q = w - e * (w.dot(e) / e.dot(e).max(1e-12)).clamp(0.0, 1.0);
    q.dot(q)
}

/// Distance to the minor arc from a to b round c.
#[inline]
fn arc_dist(p: Vec2, a: Vec2, b: Vec2, c: Vec2) -> f32 {
    let (u, v, w) = (a - c, b - c, p - c);
    let sg = if u.perp_dot(v) >= 0.0 { 1.0 } else { -1.0 };
    if u.perp_dot(w) * sg >= 0.0 && w.perp_dot(v) * sg >= 0.0 {
        (w.length() - u.length()).abs()
    } else {
        (p - a).length().min((p - b).length())
    }
}

/// Distance to the quadratic Bézier a (control c) b: the nearest of five
/// samples, then four Newton steps on (P − p) · P' (a descent whatever its
/// curvature there).
#[inline]
fn quad_dist(p: Vec2, a: Vec2, b: Vec2, c: Vec2) -> f32 {
    let (k1, k2) = ((c - a) * 2.0, a - c * 2.0 + b);
    let at = |t: f32| a + (k1 + k2 * t) * t;
    let mut best = f32::MAX;
    let mut t = 0.0f32;
    for i in 0..5 {
        let s = i as f32 * 0.25;
        let q = at(s) - p;
        let d = q.dot(q);
        if d < best {
            best = d;
            t = s;
        }
    }
    for _ in 0..4 {
        let q = at(t) - p;
        let dp = k1 + k2 * (2.0 * t);
        let g = q.dot(dp);
        let h = dp.dot(dp) + q.dot(k2 * 2.0);
        t = (t - g / h.max(1e-9 + 0.1 * dp.dot(dp))).clamp(0.0, 1.0);
    }
    let q = at(t) - p;
    best.min(q.dot(q)).sqrt()
}

/// Whether p lies between a curved piece and its chord.
#[inline]
fn in_sliver(kind: u32, p: Vec2, a: Vec2, b: Vec2, c: Vec2) -> bool {
    if kind == 1 {
        let (e, w) = (b - a, p - a);
        (p - c).length_squared() < (a - c).length_squared() && (e.perp_dot(w) > 0.0) != (e.perp_dot(c - a) > 0.0)
    } else {
        // the curve is u² = v in the coordinates where a = (0, 0),
        // c = (½, 0), b = (1, 1) (Loop and Blinn)
        let (e1, e2, w) = (c - a, b - a, p - a);
        let det = e1.perp_dot(e2);
        if det.abs() < 1e-12 {
            return false;
        }
        let s = w.perp_dot(e2) / det;
        let t = e1.perp_dot(w) / det;
        let u = 0.5 * s + t;
        s > 0.0 && u * u - t < 0.0
    }
}

/// A profile's signed distance: its pieces (rows from `off`: [a, c], the
/// kinds packed after them), the sign by the chords' crossings with each
/// curved piece's sliver between it and its chord taken in or out.
fn sd_profile(aux: &[[f32; 4]], off: usize, count: usize, p: Vec2) -> f32 {
    let row = |i: usize| aux.get(off + i).copied().unwrap_or([0.0; 4]);
    let kind = |i: usize| aux.get(off + count + i / 4).map(|v| v[i % 4]).unwrap_or(0.0) as u32;
    let mut d2 = f32::MAX;
    let mut s = 1.0f32;
    for i in 0..count {
        let r = row(i);
        let rn = row((i + 1) % count);
        let (a, c, b) = (Vec2::new(r[0], r[1]), Vec2::new(r[2], r[3]), Vec2::new(rn[0], rn[1]));
        let (e, w) = (b - a, p - a);
        let c1 = p.y >= a.y;
        let c2 = p.y < b.y;
        let c3 = e.x * w.y > e.y * w.x;
        if (c1 && c2 && c3) || (!c1 && !c2 && !c3) {
            s = -s;
        }
        let k = kind(i);
        if k == 0 {
            d2 = d2.min(seg_d2(p, a, b));
        } else {
            let d = if k == 1 { arc_dist(p, a, b, c) } else { quad_dist(p, a, b, c) };
            d2 = d2.min(d * d);
            if in_sliver(k, p, a, b, c) {
                s = -s;
            }
        }
    }
    s * d2.sqrt()
}

fn sd_regular_polygon(p: Vec2, r: f32, n: f32) -> f32 {
    let an = std::f32::consts::PI / n;
    let a = p.x.atan2(p.y);
    let m = 2.0 * an;
    let bn = (a - m * (a / m).floor()) - an;
    let l = p.length();
    let mut q = Vec2::new(l * bn.cos(), l * bn.sin().abs());
    q -= r * Vec2::new(an.cos(), an.sin());
    q.y += (-q.y).clamp(0.0, r * an.sin());
    q.length() * q.x.signum()
}

/// Evaluates a primitive in its local space. `w` = the 4 words of the instruction.
/// Rounded (r > 0) or chamfered (r < 0) intersection of two half-spaces.
#[inline]
fn wedge(qb: f32, qc: f32, r: f32, cap: f32) -> f32 {
    if r < 0.0 {
        qb.max(qc).max((qb + qc - r) * SQRT1_2)
    } else {
        let r = r.min(cap);
        let v = Vec2::new(qb + r, qc + r);
        v.max(Vec2::ZERO).length() + v.x.max(v.y).min(0.0) - r
    }
}

/// Box with one fillet per edge: the three rounded wedges of the octant,
/// and a spherical corner where they share their smallest radius.
pub fn box_edges(p: Vec3, size: Vec3, er: &dyn Fn(usize) -> f32) -> f32 {
    let q = p.abs() - size;
    let k = |sb: f32, sc: f32| -> usize {
        match (sb >= 0.0, sc >= 0.0) {
            (true, true) => 0,
            (false, true) => 1,
            (false, false) => 2,
            (true, false) => 3,
        }
    };
    let r0 = er(k(p.y, p.z));
    let r1 = er(4 + k(p.z, p.x));
    let r2 = er(8 + k(p.x, p.y));
    let mut d = wedge(q.y, q.z, r0, size.y.min(size.z)).max(wedge(q.z, q.x, r1, size.z.min(size.x))).max(wedge(q.x, q.y, r2, size.x.min(size.y)));
    let rm = r0.min(r1).min(r2).min(size.min_element());
    if rm > 0.0 {
        let qs = q + Vec3::splat(rm);
        d = d.max(qs.max(Vec3::ZERO).length() + vmax(qs).min(0.0) - rm);
    }
    d
}

/// Cylinder whose rim (top or bottom, chosen by the caller) has its own fillet.
pub fn cyl_edges(p: Vec3, size: Vec3, r: f32) -> f32 {
    let dx = Vec2::new(p.x, p.z).length() - size.x;
    let dy = p.y.abs() - size.y;
    let w = Vec2::new(dx, dy);
    if r < 0.0 {
        (w.x.max(w.y).min(0.0) + w.max(Vec2::ZERO).length()).max((dx + dy - r) * SQRT1_2)
    } else {
        let r = r.min(size.x).min(size.y);
        let w = w + Vec2::splat(r);
        w.x.max(w.y).min(0.0) + w.max(Vec2::ZERO).length() - r
    }
}

pub fn eval_prim(w: &[[f32; 4]], aux: &[[f32; 4]], p_in: Vec3) -> f32 {
    let kind = w[0][1] as u32;
    let size = Vec3::new(w[1][0], w[1][1], w[1][2]);
    let round = w[1][3].max(0.0);
    let chamfer = w[2][0].max(0.0);
    let taper = w[2][1];
    let shell = w[2][2];
    let sides = w[2][3];
    let mut p = p_in;
    let mut lip = 1.0f32;
    if taper.abs() > 1e-4 && kind != 8 && kind != 9 {
        let hy = size.y.max(1e-3);
        let t = (p.y / (2.0 * hy) + 0.5).clamp(0.0, 1.0);
        let f = (1.0 - taper * t).max(0.05);
        p.x /= f;
        p.z /= f;
        lip = f.min(1.0) * 0.85;
    }
    let edges = w[3][3] > 0.5;
    let er = |i: usize| -> f32 {
        let k = w[3][0] as usize / 2 + i / 4;
        aux.get(k).map(|v| v[i % 4]).unwrap_or(0.0)
    };
    let mut d = match kind {
        0 if w[3][3] > 1.5 => {
            // a Cube's cage: its planes after its 12 radii
            let k = w[3][0] as usize / 2 + 3;
            let row = |j: usize| aux.get(k + j).copied().unwrap_or([0.0, 0.0, 0.0, 1e9]);
            let pl = [row(0), row(1), row(2), row(3), row(4), row(5)];
            crate::cage::hexa(p, &pl, &er)
        }
        0 if edges => box_edges(p, size, &er),
        1 if edges => cyl_edges(p, size, if p.y >= 0.0 { er(0) } else { er(1) }),
        0 => {
            // box
            let r = round.min(size.min_element());
            let q = p.abs() - (size - Vec3::splat(r));
            let mut d = q.max(Vec3::ZERO).length() + vmax(q).min(0.0) - r;
            if chamfer > 0.0 {
                let q2 = p.abs() - size;
                d = d
                    .max((q2.x + q2.y + chamfer) * SQRT1_2)
                    .max((q2.x + q2.z + chamfer) * SQRT1_2)
                    .max((q2.y + q2.z + chamfer) * SQRT1_2);
            }
            d
        }
        1 => {
            // cylinder (Y)
            let r = round.min(size.x).min(size.y);
            let dx = Vec2::new(p.x, p.z).length() - size.x;
            let dy = p.y.abs() - size.y;
            let mut d = extrude(dx + r, dy + r) - r;
            if chamfer > 0.0 {
                d = d.max((dx + dy + chamfer) * SQRT1_2);
            }
            d
        }
        2 => {
            // ellipsoid
            let r = size.max(Vec3::splat(1e-3));
            let k0 = (p / r).length();
            let k1 = (p / (r * r)).length();
            if k1 < 1e-6 {
                -r.min_element()
            } else {
                k0 * (k0 - 1.0) / k1
            }
        }
        3 => {
            // capsule (Y)
            let mut q = p;
            q.y -= q.y.clamp(-size.y, size.y);
            q.length() - size.x
        }
        4 => {
            // torus (XZ plane)
            let q = Vec2::new(Vec2::new(p.x, p.z).length() - size.x, p.y);
            q.length() - size.z
        }
        5 => {
            // capped cone: size.x bottom radius, size.y half height, size.z top radius
            let r = round.min(size.y);
            let h = size.y - r;
            let r1 = (size.x - r).max(0.0);
            let r2 = (size.z - r).max(0.0);
            let q = Vec2::new(Vec2::new(p.x, p.z).length(), p.y);
            let k1 = Vec2::new(r2, h);
            let k2 = Vec2::new(r2 - r1, 2.0 * h);
            let ca = Vec2::new(q.x - q.x.min(if q.y < 0.0 { r1 } else { r2 }), q.y.abs() - h);
            let cb = q - k1 + k2 * ((k1 - q).dot(k2) / k2.dot(k2).max(1e-9)).clamp(0.0, 1.0);
            let s = if cb.x < 0.0 && ca.y < 0.0 { -1.0 } else { 1.0 };
            s * ca.dot(ca).min(cb.dot(cb)).sqrt() - r
        }
        6 => {
            // regular prism (Y)
            let r = round.min(size.y);
            let d2 = sd_regular_polygon(Vec2::new(p.x, p.z), size.x - r, sides.max(3.0));
            extrude(d2, p.y.abs() - size.y + r) - r
        }
        7 => {
            // tube
            let r = round;
            let mid = (size.x + size.z) * 0.5;
            let half = ((size.x - size.z) * 0.5).max(1e-3);
            let d2 = (Vec2::new(p.x, p.z).length() - mid).abs() - half;
            extrude(d2 + r, p.y.abs() - size.y + r) - r
        }
        8 => {
            let off = w[3][0] as usize;
            let count = w[3][1] as usize;
            let mode = w[3][2];
            if count < 3 {
                EMPTY_DIST
            } else if mode > 0.5 {
                let q = Vec2::new(Vec2::new(p.x, p.z).length(), p.y);
                sd_profile(aux, off, count, q) - round
            } else {
                let d2 = sd_profile(aux, off, count, Vec2::new(p.x, p.y));
                extrude(d2 + round, p.z.abs() - size.z + round) - round
            }
        }
        9 => {
            // a Polyhedron: the largest of its planes' distances
            let (off, count) = (w[3][0] as usize, w[3][1] as usize);
            if count < 4 {
                EMPTY_DIST
            } else {
                let mut d = f32::MIN;
                for i in 0..count {
                    let q = aux.get(off + i).copied().unwrap_or([0.0, 0.0, 0.0, 1e9]);
                    d = d.max(q[0] * p.x + q[1] * p.y + q[2] * p.z - q[3]);
                }
                d - round
            }
        }
        _ => EMPTY_DIST,
    };
    if shell > 0.0 {
        // shell: hollow, a wall `shell` thick inside the outer surface
        let h = shell * 0.5;
        d = (d + h).abs() - h;
    }
    d * lip
}

/// Blend size of a combine at world point `pw`: its own blend, or more near
/// one of its local junction fillets (`BlendZone::k_at`, same in sdf.wgsl).
pub fn zone_k(w: &[[f32; 4]], aux: &[[f32; 4]], pw: Vec3) -> f32 {
    let mut k = w[0][2];
    let (mut row, n) = (w[2][0] as usize, w[2][1] as usize);
    for _ in 0..n {
        let Some(h) = aux.get(row) else { break };
        let np = h[1] as usize;
        // (BlendZone::k_at without allocating)
        let pt = |i: usize| aux.get(row + 1 + i).map(|v| Vec3::new(v[0], v[1], v[2])).unwrap_or(Vec3::ZERO);
        let mut d = if np == 1 { (pw - pt(0)).length() } else { f32::MAX };
        for i in 0..np.saturating_sub(1) {
            let (a, b) = (pt(i), pt(i + 1));
            let ab = b - a;
            let t = ((pw - a).dot(ab) / ab.length_squared().max(1e-9)).clamp(0.0, 1.0);
            d = d.min((pw - (a + ab * t)).length());
        }
        let r = h[0];
        let reach = r * 1.5 + 0.5;
        let fade = (r * 2.0).max(3.0);
        let t = ((d - reach) / fade).clamp(0.0, 1.0);
        k = k.max(r * (1.0 - t * t * (3.0 - 2.0 * t)));
        row += 1 + np;
    }
    k
}

/// Combines accumulated `a` with new `b`. Returns (distance, material).
pub fn combine(a: (f32, f32), b: (f32, f32), w: &[[f32; 4]]) -> (f32, f32) {
    let mode = w[0][1] as u32;
    let k = w[0][2];
    let chamfer = w[0][3] > 0.5;
    let depth = w[1][0];
    let width = w[1][1];
    let (da, ma) = a;
    let (db, mb) = b;
    match mode {
        0 => {
            let m = if db < da { mb } else { ma };
            let d = if k <= 0.0 {
                da.min(db)
            } else if chamfer {
                da.min(db).min((da + db - k) * SQRT1_2)
            } else {
                let h = (k - (da - db).abs()).max(0.0) / k;
                da.min(db) - h * h * k * 0.25
            };
            (d, m)
        }
        1 | 2 => {
            let nb = if mode == 1 { -db } else { db };
            let m = if nb > da { mb } else { ma };
            let d = if k <= 0.0 {
                da.max(nb)
            } else if chamfer {
                da.max(nb).max((da + nb + k) * SQRT1_2)
            } else {
                let h = (k - (da - nb).abs()).max(0.0) / k;
                da.max(nb) + h * h * k * 0.25
            };
            (d, m)
        }
        3 => (da.max((da + depth).min(width - db.abs())), ma),
        4 => {
            let t = (da - depth).max(db.abs() - width);
            let m = if t < da { mb } else { ma };
            (da.min(t), m)
        }
        _ => (da, ma),
    }
}

impl Program {
    pub fn is_empty(&self) -> bool {
        self.prim_count == 0
    }

    /// Runs the program at world point `pw`. Returns (distance, material id).
    pub fn eval(&self, pw: Vec3) -> (f32, u32) {
        self.run::<false>(&self.code, pw, &mut 0)
    }

    /// `code` run in place of the program's own (a pruned copy of it,
    /// `tape::Tape::emit`: it reads this program's aux rows).
    pub fn eval_code(&self, code: &[[f32; 4]], pw: Vec3) -> (f32, u32) {
        self.run::<false>(code, pw, &mut 0)
    }

    pub fn dist_code(&self, code: &[[f32; 4]], p: Vec3) -> f32 {
        self.eval_code(code, p).0
    }

    pub fn normal_code(&self, code: &[[f32; 4]], p: Vec3, eps: f32) -> Vec3 {
        let k1 = Vec3::new(1.0, -1.0, -1.0);
        let k2 = Vec3::new(-1.0, -1.0, 1.0);
        let k3 = Vec3::new(-1.0, 1.0, -1.0);
        let k4 = Vec3::new(1.0, 1.0, 1.0);
        let n = k1 * self.dist_code(code, p + k1 * eps)
            + k2 * self.dist_code(code, p + k2 * eps)
            + k3 * self.dist_code(code, p + k3 * eps)
            + k4 * self.dist_code(code, p + k4 * eps);
        n.normalize_or(Vec3::Y)
    }

    /// How many instructions the interpreter runs at `pw` (the stress
    /// probe: what one evaluation costs).
    pub fn steps(&self, pw: Vec3) -> usize {
        let mut n = 0;
        self.run::<true>(&self.code, pw, &mut n);
        n
    }

    fn run<const COUNT: bool>(&self, code: &[[f32; 4]], pw: Vec3, steps: &mut usize) -> (f32, u32) {
        self.exec::<COUNT>(code, None, pw, steps)
    }

    /// The program's stretches `segs` (rows `from..to` of `code`) run in
    /// turn on one stack begun with the empty set: a region's links
    /// (`tape::Regions`), as the raymarcher runs them.
    pub fn eval_links(&self, segs: &[(usize, usize)], pw: Vec3) -> (f32, u32) {
        self.exec::<false>(&self.code, Some(segs), pw, &mut 0)
    }

    /// The interpreter: the whole of `code` to its END, or (`segs`) those
    /// stretches of it one after the other, the result the stack's top.
    fn exec<const COUNT: bool>(&self, code: &[[f32; 4]], segs: Option<&[(usize, usize)]>, pw: Vec3, steps: &mut usize) -> (f32, u32) {
        let mut stack = [(EMPTY_DIST, 0.0f32); STACK_SIZE];
        let mut sp = 0usize;
        let mut p = pw;
        let mut sc = 1.0f32;
        let mut pc = 0usize;
        let mut end = code.len();
        let mut seg = 0usize;
        if segs.is_some() {
            sp = 1;
            end = 0;
        }
        loop {
            if pc + INSTR_WORDS > end {
                match segs {
                    Some(s) if seg < s.len() => {
                        (pc, end) = (s[seg].0, s[seg].1.min(code.len()));
                        seg += 1;
                        p = pw;
                        sc = 1.0;
                        continue;
                    }
                    _ => break,
                }
            }
            let w = &code[pc..pc + INSTR_WORDS];
            let op = w[0][0] as u32;
            if COUNT {
                *steps += 1;
            }
            match op {
                OP_END => break,
                OP_EMPTY => {
                    if sp < STACK_SIZE {
                        stack[sp] = (EMPTY_DIST, 0.0);
                        sp += 1;
                    }
                }
                OP_BOUND => {
                    let c = Vec3::new(w[1][0], w[1][1], w[1][2]);
                    let bd = (pw - c).length() - w[1][3];
                    let a = if sp > 0 { stack[sp - 1].0 } else { EMPTY_DIST };
                    if bd > a.abs() + w[0][2] + 0.5 {
                        let neutral = if w[0][1] as u32 == 2 { bd } else { EMPTY_DIST };
                        if sp < STACK_SIZE {
                            stack[sp] = (neutral, 0.0);
                            sp += 1;
                        }
                        pc += (w[0][3] as usize + 1) * INSTR_WORDS;
                        continue;
                    }
                }
                OP_RESET => {
                    p = pw;
                    sc = 1.0;
                }
                OP_AFFINE => {
                    let r0 = Vec4::from_array(w[1]);
                    let r1 = Vec4::from_array(w[2]);
                    let r2 = Vec4::from_array(w[3]);
                    let p4 = p.extend(1.0);
                    p = Vec3::new(r0.dot(p4), r1.dot(p4), r2.dot(p4));
                    sc *= w[0][1];
                }
                OP_RADIAL => {
                    let n = w[0][1].max(1.0);
                    let axis = w[0][2] as u32;
                    let (u, v) = match axis {
                        0 => (p.y, p.z),
                        1 => (p.z, p.x),
                        _ => (p.x, p.y),
                    };
                    // angle measured from the first in-plane axis
                    let sector = std::f32::consts::TAU / n;
                    let a = v.atan2(u);
                    let a2 = a + sector * 0.5;
                    let mut a3 = a2 - sector * (a2 / sector).floor() - sector * 0.5;
                    if w[0][3] > 0.5 && n > 1.5 {
                        a3 -= if a3 >= 0.0 { sector } else { -sector };
                    }
                    let l = (u * u + v * v).sqrt();
                    let (nu, nv) = (l * a3.cos(), l * a3.sin());
                    match axis {
                        0 => {
                            p.y = nu;
                            p.z = nv;
                        }
                        1 => {
                            p.z = nu;
                            p.x = nv;
                        }
                        _ => {
                            p.x = nu;
                            p.y = nv;
                        }
                    }
                }
                OP_LINEAR => {
                    let n = w[0][1].max(1.0);
                    let step = Vec3::new(w[1][0], w[1][1], w[1][2]);
                    let origin = Vec3::new(w[2][0], w[2][1], w[2][2]);
                    let ss = step.dot(step);
                    if ss > 1e-9 {
                        let u = (p - origin).dot(step) / ss;
                        let mut t = u.round().clamp(0.0, n - 1.0);
                        if w[0][2] > 0.5 {
                            t = (t + if u > t { 1.0 } else { -1.0 }).clamp(0.0, n - 1.0);
                        }
                        p -= step * t;
                    }
                }
                OP_MIRROR => {
                    // 1: folded onto the + side, -1: onto the − side
                    if w[0][1] > 0.5 {
                        p.x = p.x.abs();
                    } else if w[0][1] < -0.5 {
                        p.x = -p.x.abs();
                    }
                    if w[0][2] > 0.5 {
                        p.y = p.y.abs();
                    } else if w[0][2] < -0.5 {
                        p.y = -p.y.abs();
                    }
                    if w[0][3] > 0.5 {
                        p.z = p.z.abs();
                    } else if w[0][3] < -0.5 {
                        p.z = -p.z.abs();
                    }
                }
                OP_PRIM => {
                    let d = eval_prim(w, &self.aux, p) * sc;
                    if sp < STACK_SIZE {
                        stack[sp] = (d, w[0][2]);
                        sp += 1;
                    }
                }
                OP_COMBINE => {
                    if sp >= 2 {
                        let b = stack[sp - 1];
                        let a = stack[sp - 2];
                        sp -= 1;
                        let mut w2 = [w[0], w[1], w[2], w[3]];
                        w2[0][2] = zone_k(w, &self.aux, pw);
                        stack[sp - 1] = combine(a, b, &w2);
                    }
                }
                _ => {}
            }
            pc += INSTR_WORDS;
        }
        if sp == 0 {
            return (EMPTY_DIST, 0);
        }
        let top = if segs.is_some() { stack[sp - 1] } else { stack[0] };
        (top.0, top.1 as u32)
    }

    pub fn dist(&self, p: Vec3) -> f32 {
        self.eval(p).0
    }

    pub fn normal(&self, p: Vec3, eps: f32) -> Vec3 {
        let k1 = Vec3::new(1.0, -1.0, -1.0);
        let k2 = Vec3::new(-1.0, -1.0, 1.0);
        let k3 = Vec3::new(-1.0, 1.0, -1.0);
        let k4 = Vec3::new(1.0, 1.0, 1.0);
        let n = k1 * self.dist(p + k1 * eps)
            + k2 * self.dist(p + k2 * eps)
            + k3 * self.dist(p + k3 * eps)
            + k4 * self.dist(p + k4 * eps);
        n.normalize_or(Vec3::Y)
    }

    /// Sphere-traces a ray. Returns the hit distance along `dir`.
    pub fn raycast(&self, origin: Vec3, dir: Vec3, max_t: f32) -> Option<f32> {
        if self.is_empty() {
            return None;
        }
        let mut t = 0.0f32;
        for _ in 0..400 {
            let d = self.dist(origin + dir * t);
            if d.abs() < 1e-3 * (1.0 + t * 0.01) {
                return Some(t);
            }
            t += d * 0.9;
            if t > max_t {
                break;
            }
        }
        None
    }

    /// Raw words as a flat f32 slice (for GPU upload).
    pub fn code_f32(&self) -> &[f32] {
        bytemuck::cast_slice(&self.code)
    }
}
