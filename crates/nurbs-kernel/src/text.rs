//! Text (the list of 18 Dec.): a string laid out in one of the app's fonts
//! as closed outlines of lines and Béziers, put in the unit box of its
//! feature (a `Prim::Profile`: x along the line, its letters' up along
//! local −Z, its depth along +Y). The kernel makes each outer outline with
//! its holes a flat face and pulls them to the depth (`build::text_solid`).

use serde::{Deserialize, Serialize};
use ttf_parser::OutlineBuilder;

/// The fonts a text can take (the app's own, so a document reads the same
/// on every machine).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default, Serialize, Deserialize)]
pub enum TextFont {
    #[default]
    SemiBold,
    Regular,
    Medium,
    Mono,
}

impl TextFont {
    pub const ALL: [TextFont; 4] = [TextFont::Regular, TextFont::Medium, TextFont::SemiBold, TextFont::Mono];
    pub fn label(self) -> &'static str {
        match self {
            TextFont::Regular => "Regular",
            TextFont::Medium => "Medium",
            TextFont::SemiBold => "Bold",
            TextFont::Mono => "Mono",
        }
    }
    fn data(self) -> &'static [u8] {
        match self {
            TextFont::Regular => include_bytes!("../../nurbs-app/assets/Inter-Regular.ttf"),
            TextFont::Medium => include_bytes!("../../nurbs-app/assets/Inter-Medium.ttf"),
            TextFont::SemiBold => include_bytes!("../../nurbs-app/assets/Inter-SemiBold.ttf"),
            TextFont::Mono => include_bytes!("../../nurbs-app/assets/JetBrainsMono-Medium.ttf"),
        }
    }
}

fn is_zero(v: &f64) -> bool {
    *v == 0.0
}

/// A text: its string (lines parted by '\n', each centred), its font, the
/// room added between letters (a fraction of the letters' size).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Text {
    pub string: String,
    #[serde(default)]
    pub font: TextFont,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub spacing: f64,
}

impl Text {
    pub fn new(s: &str) -> Text {
        Text { string: s.into(), font: TextFont::default(), spacing: 0.0 }
    }
}

/// A piece of an outline, from the end of the piece before it.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Seg {
    Line([f64; 2]),
    Quad([f64; 2], [f64; 2]),
    Cubic([f64; 2], [f64; 2], [f64; 2]),
}

impl Seg {
    pub fn end(&self) -> [f64; 2] {
        match *self {
            Seg::Line(p) | Seg::Quad(_, p) | Seg::Cubic(_, _, p) => p,
        }
    }
    fn map(&self, f: &impl Fn([f64; 2]) -> [f64; 2]) -> Seg {
        match *self {
            Seg::Line(p) => Seg::Line(f(p)),
            Seg::Quad(c, p) => Seg::Quad(f(c), f(p)),
            Seg::Cubic(a, b, p) => Seg::Cubic(f(a), f(b), f(p)),
        }
    }
}

/// A closed outline: its start and its pieces (the last ends on the start).
#[derive(Clone, Debug, PartialEq)]
pub struct Loop {
    pub start: [f64; 2],
    pub segs: Vec<Seg>,
}

impl Loop {
    /// Points along it (each curve cut in 8).
    pub fn polyline(&self) -> Vec<[f64; 2]> {
        let mut out = vec![self.start];
        let mut cur = self.start;
        for s in &self.segs {
            match *s {
                Seg::Line(p) => out.push(p),
                Seg::Quad(c, p) => {
                    for k in 1..=8 {
                        let t = k as f64 / 8.0;
                        let u = 1.0 - t;
                        out.push([u * u * cur[0] + 2.0 * u * t * c[0] + t * t * p[0], u * u * cur[1] + 2.0 * u * t * c[1] + t * t * p[1]]);
                    }
                }
                Seg::Cubic(a, b, p) => {
                    for k in 1..=8 {
                        let t = k as f64 / 8.0;
                        let u = 1.0 - t;
                        let (w0, w1, w2, w3) = (u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t);
                        out.push([w0 * cur[0] + w1 * a[0] + w2 * b[0] + w3 * p[0], w0 * cur[1] + w1 * a[1] + w2 * b[1] + w3 * p[1]]);
                    }
                }
            }
            cur = s.end();
        }
        out
    }
    /// The same outline run the other way.
    pub fn reversed(&self) -> Loop {
        let mut pts = vec![self.start];
        pts.extend(self.segs.iter().map(|s| s.end()));
        // pts[k] is the start of seg k, pts[k + 1] its end (the last = start)
        let n = self.segs.len();
        let segs = (0..n).rev().map(|k| match self.segs[k] {
            Seg::Line(_) => Seg::Line(pts[k]),
            Seg::Quad(c, _) => Seg::Quad(c, pts[k]),
            Seg::Cubic(a, b, _) => Seg::Cubic(b, a, pts[k]),
        }).collect();
        Loop { start: pts[n], segs }
    }
    /// Twice its signed area (counter-clockwise > 0).
    pub fn area2(&self) -> f64 {
        area2(&self.polyline())
    }
    fn map(&self, f: impl Fn([f64; 2]) -> [f64; 2]) -> Loop {
        Loop { start: f(self.start), segs: self.segs.iter().map(|s| s.map(&f)).collect() }
    }
}

/// A flat face of a text: its outer outline and its holes.
#[derive(Clone, Debug, PartialEq)]
pub struct Region {
    pub outer: Loop,
    pub holes: Vec<Loop>,
}

/// A text laid out in font units: its outlines, its box (the whole line
/// box: from the last line's descender to the first's ascender, from the
/// pen's start to the widest line's end) and its capitals' height.
#[derive(Clone, Debug)]
pub struct Layout {
    pub loops: Vec<Loop>,
    pub lo: [f64; 2],
    pub hi: [f64; 2],
    pub cap: f64,
}

impl Layout {
    /// Width over height of its box.
    pub fn aspect(&self) -> f64 {
        let h = (self.hi[1] - self.lo[1]).max(1e-9);
        ((self.hi[0] - self.lo[0]) / h).max(0.05)
    }
    /// The capitals' height over the box's height.
    pub fn cap_share(&self) -> f64 {
        (self.cap / (self.hi[1] - self.lo[1]).max(1e-9)).clamp(0.05, 1.0)
    }
}

struct Pen {
    loops: Vec<Loop>,
    cur: Option<Loop>,
    at: [f64; 2],
    dx: f64,
    dy: f64,
}

impl Pen {
    fn p(&self, x: f32, y: f32) -> [f64; 2] {
        [x as f64 + self.dx, y as f64 + self.dy]
    }
    fn push(&mut self, s: Seg) {
        if let Some(l) = self.cur.as_mut() {
            l.segs.push(s);
        }
        self.at = s.end();
    }
}

impl ttf_parser::OutlineBuilder for Pen {
    fn move_to(&mut self, x: f32, y: f32) {
        self.close();
        let p = self.p(x, y);
        self.cur = Some(Loop { start: p, segs: vec![] });
        self.at = p;
    }
    fn line_to(&mut self, x: f32, y: f32) {
        let p = self.p(x, y);
        self.push(Seg::Line(p));
    }
    fn quad_to(&mut self, x1: f32, y1: f32, x: f32, y: f32) {
        let (c, p) = (self.p(x1, y1), self.p(x, y));
        self.push(Seg::Quad(c, p));
    }
    fn curve_to(&mut self, x1: f32, y1: f32, x2: f32, y2: f32, x: f32, y: f32) {
        let (a, b, p) = (self.p(x1, y1), self.p(x2, y2), self.p(x, y));
        self.push(Seg::Cubic(a, b, p));
    }
    fn close(&mut self) {
        let Some(mut l) = self.cur.take() else { return };
        // ends exactly on its start; pieces of no length left out
        let near = |a: [f64; 2], b: [f64; 2]| (a[0] - b[0]).abs() < 1e-6 && (a[1] - b[1]).abs() < 1e-6;
        if !near(self.at, l.start) {
            l.segs.push(Seg::Line(l.start));
        }
        let mut cur = l.start;
        let mut segs = Vec::with_capacity(l.segs.len());
        for s in l.segs {
            let flat = match s {
                Seg::Line(p) => near(cur, p),
                Seg::Quad(c, p) => near(cur, p) && near(cur, c),
                Seg::Cubic(a, b, p) => near(cur, p) && near(cur, a) && near(cur, b),
            };
            if !flat {
                segs.push(s);
                cur = s.end();
            }
        }
        if let Some(last) = segs.last_mut() {
            let st = l.start;
            *last = match *last {
                Seg::Line(_) => Seg::Line(st),
                Seg::Quad(c, _) => Seg::Quad(c, st),
                Seg::Cubic(a, b, _) => Seg::Cubic(a, b, st),
            };
        }
        if segs.len() >= 2 {
            self.loops.push(Loop { start: l.start, segs });
        }
    }
}

/// The text laid out in its font's units (None: the font cannot be read).
pub fn layout(t: &Text) -> Option<Layout> {
    let face = ttf_parser::Face::parse(t.font.data(), 0).ok()?;
    let upem = face.units_per_em() as f64;
    let asc = face.ascender() as f64;
    let desc = face.descender() as f64;
    let line_h = asc - desc + face.line_gap().max(0) as f64;
    let cap = face.capital_height().map(|c| c as f64).unwrap_or(asc * 0.7);
    let lines: Vec<&str> = t.string.split('\n').collect();
    let fallback = face.glyph_index('?');
    let mut widths = vec![];
    for line in &lines {
        let w: f64 = line.chars().map(|ch| face.glyph_index(ch).or(fallback).and_then(|g| face.glyph_hor_advance(g)).unwrap_or(0) as f64 + t.spacing * upem).sum::<f64>() - if line.is_empty() { 0.0 } else { t.spacing * upem };
        widths.push(w.max(0.0));
    }
    let wide = widths.iter().copied().fold(0.0, f64::max);
    let mut pen = Pen { loops: vec![], cur: None, at: [0.0; 2], dx: 0.0, dy: 0.0 };
    for (i, line) in lines.iter().enumerate() {
        let mut x = (wide - widths[i]) * 0.5;
        let y = -(i as f64) * line_h;
        for ch in line.chars() {
            let Some(g) = face.glyph_index(ch).or(fallback) else { continue };
            pen.dx = x;
            pen.dy = y;
            face.outline_glyph(g, &mut pen);
            pen.close();
            x += face.glyph_hor_advance(g).unwrap_or(0) as f64 + t.spacing * upem;
        }
    }
    let lo = [0.0, desc - (lines.len().max(1) - 1) as f64 * line_h];
    let hi = [wide.max(upem * 0.25), asc];
    Some(Layout { loops: pen.loops, lo, hi, cap })
}

/// Twice the signed area inside a polyline.
fn area2(p: &[[f64; 2]]) -> f64 {
    (0..p.len()).map(|i| {
        let (a, b) = (p[i], p[(i + 1) % p.len()]);
        a[0] * b[1] - b[0] * a[1]
    }).sum()
}

/// Whether `q` is inside the polyline (even-odd).
fn inside(q: [f64; 2], p: &[[f64; 2]]) -> bool {
    let mut c = false;
    let n = p.len();
    for i in 0..n {
        let (a, b) = (p[i], p[(i + n - 1) % n]);
        if (a[1] > q[1]) != (b[1] > q[1]) && q[0] < (b[0] - a[0]) * (q[1] - a[1]) / (b[1] - a[1]) + a[0] {
            c = !c;
        }
    }
    c
}

/// The text's flat faces in the unit box (x and y each −0.5 to 0.5; y the
/// letters' up), its outlines sorted into outer ones and their holes by how
/// many others hold them.
pub fn regions(t: &Text) -> Vec<Region> {
    let Some(lay) = layout(t) else { return vec![] };
    let (w, h) = ((lay.hi[0] - lay.lo[0]).max(1e-9), (lay.hi[1] - lay.lo[1]).max(1e-9));
    let unit = |q: [f64; 2]| [(q[0] - lay.lo[0]) / w - 0.5, (q[1] - lay.lo[1]) / h - 0.5];
    let loops: Vec<Loop> = lay.loops.iter().map(|l| l.map(unit)).collect();
    let polys: Vec<Vec<[f64; 2]>> = loops.iter().map(|l| l.polyline()).collect();
    let areas: Vec<f64> = polys.iter().map(|p| area2(p).abs()).collect();
    // a point of each outline, a little in from its first piece (the
    // outlines never cross; one on another's line counts as out)
    let probe = |i: usize| polys[i][polys[i].len() / 3];
    let holders: Vec<Vec<usize>> = (0..loops.len()).map(|i| (0..loops.len()).filter(|&j| j != i && areas[j] > areas[i] && inside(probe(i), &polys[j])).collect()).collect();
    let mut out: Vec<(usize, Region)> = vec![];
    for i in 0..loops.len() {
        if holders[i].len() % 2 == 0 {
            out.push((i, Region { outer: loops[i].clone(), holes: vec![] }));
        }
    }
    for i in 0..loops.len() {
        if holders[i].len() % 2 == 1 {
            // its outer outline: the smallest one holding it with one fewer
            let parent = holders[i].iter().copied().filter(|&j| holders[j].len() + 1 == holders[i].len()).min_by(|&a, &b| areas[a].total_cmp(&areas[b]));
            if let Some(r) = parent.and_then(|p| out.iter_mut().find(|(k, _)| *k == p)) {
                r.1.holes.push(loops[i].clone());
            }
        }
    }
    out.into_iter().map(|(_, r)| r).collect()
}

/// The faces scaled to `x` × `z` mm, as the C layer reads them:
/// [faces, per face: loops, per loop: pieces, start x, y, per piece: kind
/// (0 line, 1 quadratic, 2 cubic), its points].
pub fn encode(regions: &[Region], x: f64, z: f64) -> Vec<f64> {
    let s = |q: [f64; 2]| [q[0] * x, q[1] * z];
    let mut d = vec![regions.len() as f64];
    for r in regions {
        d.push((1 + r.holes.len()) as f64);
        // the outer outline counter-clockwise, its holes clockwise (seen
        // from +Z), whatever the font's winding
        let wound = |l: &Loop, ccw: bool| if (l.area2() > 0.0) == ccw { l.clone() } else { l.reversed() };
        let loops: Vec<Loop> = std::iter::once(wound(&r.outer, true)).chain(r.holes.iter().map(|h| wound(h, false))).collect();
        for l in &loops {
            d.push(l.segs.len() as f64);
            d.extend(s(l.start));
            for seg in &l.segs {
                match *seg {
                    Seg::Line(p) => {
                        d.push(0.0);
                        d.extend(s(p));
                    }
                    Seg::Quad(c, p) => {
                        d.push(1.0);
                        d.extend(s(c));
                        d.extend(s(p));
                    }
                    Seg::Cubic(a, b, p) => {
                        d.push(2.0);
                        d.extend(s(a));
                        d.extend(s(b));
                        d.extend(s(p));
                    }
                }
            }
        }
    }
    d
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn letters_and_their_holes() {
        // A: one outer outline and its hole; B: one and two holes; i: two
        // outers; O and o: rings
        let count = |s: &str| {
            let r = regions(&Text::new(s));
            (r.len(), r.iter().map(|r| r.holes.len()).sum::<usize>())
        };
        assert_eq!(count("A"), (1, 1));
        assert_eq!(count("B"), (1, 2));
        assert_eq!(count("i"), (2, 0));
        assert_eq!(count("O"), (1, 1));
        assert_eq!(count("Bob"), (3, 4));
        assert_eq!(count("  "), (0, 0));
        // every point in the unit box, every outline closed
        for f in TextFont::ALL {
            let t = Text { string: "Forme 0.5\n@#&".into(), font: f, spacing: 0.0 };
            for r in regions(&t) {
                for l in std::iter::once(&r.outer).chain(r.holes.iter()) {
                    assert_eq!(l.segs.last().unwrap().end(), l.start);
                    for q in l.polyline() {
                        assert!(q[0] >= -0.5 - 1e-6 && q[0] <= 0.5 + 1e-6 && q[1] >= -0.5 - 1e-6 && q[1] <= 0.5 + 1e-6, "{f:?} {q:?}");
                    }
                }
            }
        }
        // two lines: half as wide for their height as one
        let one = layout(&Text::new("ABCD")).unwrap().aspect();
        let two = layout(&Text::new("AB\nCD")).unwrap().aspect();
        assert!(two < one * 0.6, "{one} {two}");
        // spacing widens it
        let wide = layout(&Text { string: "ABCD".into(), font: TextFont::SemiBold, spacing: 0.2 }).unwrap().aspect();
        assert!(wide > one * 1.1);
    }
}
