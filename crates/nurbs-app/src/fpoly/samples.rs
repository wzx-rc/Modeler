//! Test assets shared by the capture harness and the batteries.

use crate::fpoly::scene::{BoolMod, Scene};
use forme_poly::mesh::{self, Mesh};
use forme_poly::Op;
use glam::DVec3;

struct Rng(u64);
impl Rng {
    fn f(&mut self) -> f64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 11) as f64 / (1u64 << 53) as f64
    }
    fn r(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.f()
    }
}

/// A box from its low corner to its high one.
fn span(lo: [f64; 3], hi: [f64; 3]) -> Mesh {
    let mut m = mesh::cube(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]);
    m.translate(DVec3::new((lo[0] + hi[0]) / 2.0, lo[1], (lo[2] + hi[2]) / 2.0));
    m
}

/// Turned round the line along `axis` (0 X, 1 Y, 2 Z) through its middle.
fn turned(mut m: Mesh, axis: usize, deg: f64) -> Mesh {
    let Some((lo, hi)) = m.bounds() else { return m };
    let c = (lo + hi) * 0.5;
    let (s, co) = deg.to_radians().sin_cos();
    let (i, j) = [(1, 2), (2, 0), (0, 1)][axis];
    for p in &mut m.pos {
        let d = *p - c;
        let (a, b) = (d[i], d[j]);
        let mut q = d;
        q[i] = a * co - b * s;
        q[j] = a * s + b * co;
        *p = c + q;
    }
    m
}

/// What `cube_asset` made: the scene, its body, its tools by name.
pub struct Asset {
    pub scene: Scene,
    pub body: u32,
    pub tools: Vec<(String, u32)>,
}

impl Asset {
    pub fn tool(&self, name: &str) -> Option<u32> {
        self.tools.iter().find(|t| t.0 == name).map(|t| t.1)
    }
}

/// A small hard-surface module made of boxes only (Romain, 3 Dec., 14 h
/// 49: "des formes cubiques cette fois… un petit asset hard surface"): a
/// body with a pocket and a boss standing in it, five vents 2 mm apart
/// with a shallower slot across them, a notch out of a corner, a rail
/// flush with the bottom, a rabbet 2 mm behind the pocket's wall, a
/// window through, a lug on a side, a V groove along an edge (a box
/// turned 45°). `k` 0 is the asset as drawn; others move, resize and turn
/// its boxes a little, so walls get thinner, faces nearly flush and
/// edges cross at odd angles.
pub fn cube_asset(k: u64) -> Asset {
    let mut rng = Rng(0xC0BE_5EED_1234_5678 ^ (k * 104_729 + 3));
    let jit = if k == 0 { 0.0 } else { 1.0 };
    let mut s = Scene::default();
    let body = s.add("Body", span([-40.0, 0.0, -25.0], [40.0, 24.0, 25.0]));
    let mut tools: Vec<(String, u32)> = Vec::new();
    let mut bools: Vec<BoolMod> = Vec::new();
    let mut add = |s: &mut Scene, rng: &mut Rng, name: &str, op: Op, lo: [f64; 3], hi: [f64; 3], turn: Option<(usize, f64)>| {
        let (mut lo, mut hi) = (lo, hi);
        for a in 0..3 {
            let d = jit * rng.r(-2.0, 2.0);
            let g = jit * rng.r(-1.0, 1.5);
            lo[a] += d - g * 0.5;
            hi[a] += d + g * 0.5;
            if hi[a] - lo[a] < 1.0 {
                hi[a] = lo[a] + 1.0;
            }
        }
        let mut m = span(lo, hi);
        // one box in four of a moved layout is turned a little round Y
        let odd = jit > 0.0 && rng.f() < 0.25;
        if let Some((axis, deg)) = turn {
            m = turned(m, axis, deg + jit * rng.r(-6.0, 6.0));
        } else if odd {
            m = turned(m, 1, rng.r(-20.0, 20.0));
        }
        let id = s.add(name, m);
        tools.push((name.to_string(), id));
        bools.push(BoolMod { op, tool: id, on: true, snap: 0.0, key: 0 });
    };
    add(&mut s, &mut rng, "Pocket", Op::Sub, [-32.0, 20.0, -15.0], [8.0, 30.0, 15.0], None);
    add(&mut s, &mut rng, "Boss", Op::Union, [-27.0, 18.0, -5.0], [-13.0, 27.0, 5.0], None);
    for i in 0..5 {
        let x = 14.5 + 5.0 * i as f64;
        add(&mut s, &mut rng, "Vent", Op::Sub, [x, 18.0, 0.0], [x + 3.0, 30.0, 16.0], None);
    }
    add(&mut s, &mut rng, "Cross", Op::Sub, [12.0, 21.0, 6.5], [39.0, 30.0, 9.5], None);
    add(&mut s, &mut rng, "Notch", Op::Sub, [32.0, 16.0, -31.0], [46.0, 30.0, -17.0], None);
    add(&mut s, &mut rng, "Rail", Op::Union, [-30.0, 0.0, 23.0], [30.0, 6.0, 29.0], None);
    add(&mut s, &mut rng, "Rabbet", Op::Sub, [-35.0, 20.0, -31.0], [15.0, 30.0, -17.0], None);
    add(&mut s, &mut rng, "Window", Op::Sub, [17.0, -6.0, -12.0], [27.0, 34.0, -4.0], None);
    add(&mut s, &mut rng, "Lug", Op::Union, [-48.0, 8.0, -8.0], [-38.0, 16.0, 8.0], None);
    add(&mut s, &mut rng, "Groove", Op::Sub, [-35.0, 21.0, 22.0], [-5.0, 27.0, 28.0], Some((0, 45.0)));
    for b in &bools {
        s.get_mut(b.tool).unwrap().tool_of = Some(body);
    }
    s.get_mut(body).unwrap().bools = bools;
    Asset { scene: s, body, tools }
}
