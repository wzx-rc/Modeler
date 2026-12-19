//! The 3D view: background and ground grid, the part's mesh (as the kernel
//! made it, each triangle knowing its B-rep face), its edges as thin
//! anti-aliased lines, and outlines over it (the selected cutter, the shape
//! being created; faint where the part hides them). Then the UI on top.
//!
//! The faces' state (selected, under the pointer) is a small buffer read by
//! the shader: selecting never re-uploads the mesh.

use crate::view::View;
use bytemuck::{Pod, Zeroable};

const SHADER: &str = r#"
struct U {
    eye: vec4<f32>,      // xyz, w = tan(fov / 2)
    fwd: vec4<f32>,
    right: vec4<f32>,
    up: vec4<f32>,
    view: vec4<f32>,     // size (px), projection centre (px)
    params: vec4<f32>,   // near, far, line width (px), theme (0 dark, 1 light, 2 Studio dark, 3 Studio light)
    sel: vec4<f32>,      // selection colour (linear), mix
    hover: vec4<f32>,    // pre-selection colour (linear), mix
    base: vec4<f32>,     // part colour (linear), w = grid
    misc: vec4<f32>,     // x = world origin shown, y = deviation shown, z = its range (mm), w = its tolerance (mm)
    refc: vec4<f32>,     // reference mesh colour (linear), w = ghost opacity
};
@group(0) @binding(0) var<uniform> u: U;
// per face: its material (linear colour, metal, roughness, specular 0..1
// with 0.5 as the balls come, opacity) and its state
struct FaceGpu {
    color: vec3<f32>,
    flags: u32,
    metal: f32,
    rough: f32,
    spec: f32,
    alpha: f32,
};
@group(0) @binding(1) var<storage, read> faces: array<FaceGpu>;
// the Bevel modifier drawn only (`bevel_look`): per face [first segment,
// count, radius, 0], per segment [a], [b], [the other face's normal]
@group(0) @binding(2) var<storage, read> bevf: array<vec4<f32>>;
@group(0) @binding(3) var<storage, read> bevs: array<vec4<f32>>;

// The normal next to the face's hard edges turned as a round of the
// face's radius would turn it: within the round's setback from an edge
// (r tan(a / 2), a the angle between the faces), towards the other face's
// normal, half way at the edge (where the round's middle would be); a
// corner of two edges takes both.
fn bevelled(n: vec3<f32>, p: vec3<f32>, face: u32) -> vec3<f32> {
    if (face == 0xFFFFFFFFu || face >= arrayLength(&bevf)) {
        return n;
    }
    let fb = bevf[face];
    let count = u32(fb.y);
    if (count == 0u || fb.z <= 0.0) {
        return n;
    }
    let first = u32(fb.x);
    let nn = normalize(n);
    var acc = nn;
    for (var k = 0u; k < count; k = k + 1u) {
        let i = (first + k) * 3u;
        if (i + 2u >= arrayLength(&bevs)) {
            break;
        }
        let a = bevs[i].xyz;
        let b = bevs[i + 1u].xyz;
        let no = bevs[i + 2u].xyz;
        let ab = b - a;
        let t = clamp(dot(p - a, ab) / max(dot(ab, ab), 1e-12), 0.0, 1.0);
        let d = length(p - (a + ab * t));
        let c = clamp(dot(nn, no), -0.98, 1.0);
        let ang = acos(c);
        let setback = fb.z * tan(ang * 0.5);
        if (d < setback) {
            let w = 0.5 * (1.0 - d / setback);
            acc = acc + (normalize(mix(nn, no, w)) - nn);
        }
    }
    return normalize(acc);
}

fn project(p: vec3<f32>) -> vec4<f32> {
    let d = p - u.eye.xyz;
    let z = dot(d, u.fwd.xyz);
    let x = dot(d, u.right.xyz);
    let y = dot(d, u.up.xyz);
    let t = u.eye.w;
    let size = u.view.xy;
    let pp = u.view.zw;
    let near = u.params.x;
    let far = u.params.y;
    // perspective depth (affine in 1/z): exact across long triangles
    let zd = far * (z - near) / (far - near);
    return vec4<f32>(
        x * size.y / (t * size.x) + (2.0 * pp.x / size.x - 1.0) * z,
        y / t + (1.0 - 2.0 * pp.y / size.y) * z,
        min(max(zd, 0.0), max(z, 0.0)),
        z,
    );
}

fn aces(x: vec3<f32>) -> vec3<f32> {
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), vec3<f32>(0.0), vec3<f32>(1.0));
}

// ------------------------------------------------------------ background

struct BgOut {
    @builtin(position) pos: vec4<f32>,
};

@vertex fn vs_bg(@builtin(vertex_index) i: u32) -> BgOut {
    var o: BgOut;
    let x = f32((i << 1u) & 2u);
    let y = f32(i & 2u);
    o.pos = vec4<f32>(x * 2.0 - 1.0, 1.0 - y * 2.0, 1.0, 1.0);
    return o;
}

@fragment fn fs_bg(i: BgOut) -> @location(0) vec4<f32> {
    let frag = i.pos.xy;
    let half_h = u.view.y * 0.5;
    let sx = (frag.x - u.view.z) / half_h;
    let sy = -(frag.y - u.view.w) / half_h;
    let t = u.eye.w;
    let ro = u.eye.xyz;
    let rd = normalize(u.fwd.xyz + u.right.xyz * sx * t + u.up.xyz * sy * t);
    let px = t / half_h;
    if (u.params.w > 1.5) {
        return studio_bg(frag, ro, rd, px, u.params.w > 2.5);
    }
    let light = u.params.w > 0.5;
    let v = frag.y / u.view.y;
    var col = mix(vec3<f32>(0.0102, 0.0109, 0.0124), vec3<f32>(0.0074, 0.0079, 0.0090), v);
    if (light) {
        col = mix(vec3<f32>(0.47, 0.48, 0.50), vec3<f32>(0.40, 0.41, 0.43), v);
    }
    // the ground only where the ray meets it in front of the eye: from
    // under it (the eye below 0) the rays going up meet it, those going
    // down never do (tg < 0 made the fade grow without end: Romain's
    // "HDR" under the grid, 22 nov.)
    let tg = -ro.y / select(rd.y, -1e-4, abs(rd.y) < 1e-4);
    if (abs(rd.y) > 1e-4 && tg > 0.0) {
        let gp = ro + rd * tg;
        var gcol = vec3<f32>(0.0125, 0.0133, 0.0150);
        if (light) {
            gcol = vec3<f32>(0.40, 0.41, 0.43);
        }
        if (u.base.w > 0.5) {
            let foot = tg * px * 1.5;
            let c1 = abs(fract(gp.xz / 10.0 + 0.5) - 0.5) * 10.0;
            let l1 = 1.0 - smoothstep(0.0, foot + 0.05, min(c1.x, c1.y));
            let c2 = abs(fract(gp.xz / 50.0 + 0.5) - 0.5) * 50.0;
            let l2 = 1.0 - smoothstep(0.0, foot + 0.08, min(c2.x, c2.y));
            let fade = exp(-tg * 0.0016);
            // Romain, 19 nov.: the grid lines barely there, white at about
            // 10 % (the 50 mm ones a hair more), no tint
            let l = max(l1 * 0.8, l2);
            if (light) {
                gcol = gcol - vec3<f32>(0.045, 0.045, 0.045) * l * fade;
            } else {
                gcol = gcol + vec3<f32>(0.0105, 0.0105, 0.0105) * l * fade;
            }
            // world origin: the main axes (X and Z) and a ring round it in a
            // light, airy grey
            if (u.misc.x > 0.5) {
                let w = foot * 1.3 + 0.12;
                let ax = 1.0 - smoothstep(0.0, w, abs(gp.z));
                let az = 1.0 - smoothstep(0.0, w, abs(gp.x));
                let ring = 1.0 - smoothstep(0.0, w, abs(length(gp.xz) - 2.5));
                var grey = vec3<f32>(0.068, 0.069, 0.072);
                if (light) {
                    grey = vec3<f32>(0.22, 0.225, 0.235);
                }
                let f = 0.35 + 0.65 * fade;
                gcol = mix(gcol, grey, max(ax, az) * f);
                gcol = mix(gcol, grey, ring * 0.8);
            }
        }
        let fog = clamp(tg / 2600.0, 0.0, 1.0);
        col = mix(gcol, col, fog);
    }
    return vec4<f32>(aces(col * 1.9), 1.0);
}

// The Studio interface's background (the mock-up D3, Romain 22 nov.): a
// soft radial studio light behind the part, the ground not drawn, only its
// grid lines fading out with the distance and towards the screen's edges.
// Its colours are the mock-up's own (sRGB), so no tone mapping.
fn to_linear(c: vec3<f32>) -> vec3<f32> {
    return pow((c + vec3<f32>(0.055)) / 1.055, vec3<f32>(2.4));
}

fn studio_bg(frag: vec2<f32>, ro: vec3<f32>, rd: vec3<f32>, px: f32, light: bool) -> vec4<f32> {
    let uv = frag / u.view.xy;
    let d = clamp(length((uv - vec2<f32>(0.5, 0.42)) / 0.75), 0.0, 1.0);
    var c0 = vec3<f32>(48.0, 52.0, 59.0) / 255.0;
    var c1 = vec3<f32>(35.0, 38.0, 43.0) / 255.0;
    var c2 = vec3<f32>(24.0, 25.0, 29.0) / 255.0;
    var line = vec3<f32>(54.0, 58.0, 66.0) / 255.0;
    var axis = vec3<f32>(74.0, 79.0, 88.0) / 255.0;
    if (light) {
        c0 = vec3<f32>(250.0, 251.0, 252.0) / 255.0;
        c1 = vec3<f32>(238.0, 240.0, 243.0) / 255.0;
        c2 = vec3<f32>(223.0, 227.0, 232.0) / 255.0;
        line = vec3<f32>(205.0, 210.0, 217.0) / 255.0;
        axis = vec3<f32>(179.0, 186.0, 195.0) / 255.0;
    }
    var col = mix(c0, c1, smoothstep(0.0, 0.6, d));
    col = mix(col, c2, smoothstep(0.6, 1.0, d));
    let tg = -ro.y / select(rd.y, -1e-4, abs(rd.y) < 1e-4);
    if (abs(rd.y) > 1e-4 && tg > 0.0 && u.base.w > 0.5) {
        let gp = ro + rd * tg;
        let foot = tg * px * 1.2;
        let c1g = abs(fract(gp.xz / 10.0 + 0.5) - 0.5) * 10.0;
        let l1 = 1.0 - smoothstep(0.0, foot + 0.04, min(c1g.x, c1g.y));
        let c2g = abs(fract(gp.xz / 50.0 + 0.5) - 0.5) * 50.0;
        let l2 = 1.0 - smoothstep(0.0, foot + 0.06, min(c2g.x, c2g.y));
        // fading with the distance, and towards the screen's edges (the
        // mock-up's mask)
        let mask = 1.0 - smoothstep(0.55, 1.05, length((uv - vec2<f32>(0.5, 0.58)) / 0.5));
        let fade = exp(-tg * 0.0022) * mask;
        col = mix(col, line, max(l1 * 0.75, l2) * fade);
        if (u.misc.x > 0.5) {
            let w = foot * 1.3 + 0.1;
            let ax = 1.0 - smoothstep(0.0, w, abs(gp.z));
            let az = 1.0 - smoothstep(0.0, w, abs(gp.x));
            col = mix(col, axis, max(ax, az) * fade);
        }
    }
    return vec4<f32>(to_linear(col), 1.0);
}

// ------------------------------------------------------------------ mesh

struct MIn {
    @location(0) pos: vec3<f32>,
    @location(1) nrm: vec3<f32>,
    @location(2) face: u32,
    @location(3) dev: f32,
};
struct MOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) nrm: vec3<f32>,
    @location(1) wpos: vec3<f32>,
    @location(2) @interpolate(flat) face: u32,
    @location(3) dev: f32,
};

@vertex fn vs_mesh(i: MIn) -> MOut {
    var o: MOut;
    o.clip = project(i.pos);
    // a surface with no thickness laid on the scan: pulled a little
    // towards the eye so the scan under it does not hide it
    if (i.face != 0xFFFFFFFFu && (faces[i.face].flags & 4u) != 0u) {
        let d = u.eye.xyz - i.pos;
        o.clip = project(i.pos + d * 0.02);
    }
    o.nrm = i.nrm;
    o.wpos = i.pos;
    o.face = i.face;
    o.dev = i.dev;
    return o;
}

// the part's distance to the reference (mm, + outside it): green within
// the tolerance, then yellow to red outside, cyan to blue inside (linear)
fn deviation_color(d: f32) -> vec3<f32> {
    let range = max(u.misc.z, 1e-4);
    let tol = u.misc.w;
    let green = vec3<f32>(0.05, 0.45, 0.10);
    if (abs(d) <= tol) {
        return green;
    }
    let t = clamp((abs(d) - tol) / max(range - tol, 1e-4), 0.0, 1.0);
    if (d > 0.0) {
        let yellow = vec3<f32>(0.80, 0.62, 0.02);
        let red = vec3<f32>(0.75, 0.04, 0.03);
        return select(mix(yellow, red, (t - 0.5) * 2.0), mix(green, yellow, t * 2.0), t < 0.5);
    }
    let cyan = vec3<f32>(0.03, 0.50, 0.70);
    let blue = vec3<f32>(0.04, 0.08, 0.75);
    return select(mix(cyan, blue, (t - 0.5) * 2.0), mix(green, cyan, t * 2.0), t < 0.5);
}

// the light on a face: what it scatters and its highlights (linear)
struct Lit {
    diff: vec3<f32>,
    spec: vec3<f32>,
};

fn tone(c: vec3<f32>) -> vec3<f32> {
    return pow(aces(c * 0.9), vec3<f32>(1.0 / 2.2));
}

// the part's faces, or the reference mesh (face 0xFFFFFFFF: its colour,
// matte)
fn light(i: MOut) -> Lit {
    var n = normalize(i.nrm);
    let v = normalize(u.eye.xyz - i.wpos);
    if (dot(n, v) < 0.0) {
        n = -n;
    }
    var base = u.refc.rgb;
    var metal = 0.0;
    var rough = 0.85;
    // the material's specular: 1 as the balls come, 0 none, 2 twice
    var k = 1.0;
    // how much light it lets in under its surface (the flags' 2nd byte)
    var trans = 0.0;
    if (i.face != 0xFFFFFFFFu) {
        let fc = faces[i.face];
        base = fc.color;
        if (u.misc.y > 0.5 && abs(i.dev) < 1e8) {
            base = deviation_color(i.dev);
        }
        let flags = fc.flags;
        if ((flags & 1u) != 0u) {
            base = mix(base, u.sel.rgb, u.sel.a);
        } else if ((flags & 2u) != 0u) {
            base = mix(base, u.hover.rgb, u.hover.a);
        }
        metal = fc.metal;
        rough = fc.rough;
        k = fc.spec * 2.0;
        trans = f32((flags >> 8u) & 255u) / 255.0;
    }
    let key = normalize(-u.right.xyz * 0.45 + u.up.xyz * 0.8 - u.fwd.xyz * 0.55);
    let fill = normalize(u.right.xyz * 0.7 - u.up.xyz * 0.2 - u.fwd.xyz * 0.6);
    let h = normalize(key + v);
    let sky = 0.5 + 0.5 * dot(n, u.up.xyz);
    // a translucent material: the key light wraps further round it (the
    // light that went in comes out past the terminator)
    let wrap = 0.4 * trans;
    let dk = max((dot(n, key) + wrap) / (1.0 + wrap), 0.0);
    let diff = dk * 0.95 + max(dot(n, fill), 0.0) * 0.18 + 0.05 + 0.07 * sky;
    // sharper, stronger and tinted highlights on metals; a sky / ground
    // reflection gives them their look. Past its usual specular a
    // material gets glossier: a sharper highlight and a clear coat
    // reflecting the sky at grazing angles
    let gloss = max(k - 1.0, 0.0);
    let shine = mix(110.0, 8.0, rough) * (1.0 + 2.0 * gloss);
    let spec = pow(max(dot(n, h), 0.0), shine) * mix(0.18, 0.9, metal) * (1.0 - 0.6 * rough) * k * (1.0 + gloss);
    // a translucent material has no white rim (its edges go darker, below)
    let rim = pow(1.0 - max(dot(n, v), 0.0), 4.0) * 0.08 * (1.0 - trans);
    let r = reflect(-v, n);
    let env = mix(vec3<f32>(0.10, 0.10, 0.11), vec3<f32>(0.85, 0.87, 0.9), clamp(0.5 + 0.5 * dot(r, u.up.xyz), 0.0, 1.0));
    let spec_col = mix(vec3<f32>(1.0), base, metal);
    let fres = pow(1.0 - max(dot(n, v), 0.0), 5.0);
    let coat = env * (0.04 + 0.6 * fres * (1.0 - 0.85 * trans)) * gloss * (1.0 - metal) * 0.7;
    var o: Lit;
    o.diff = base * diff * (1.0 - 0.75 * metal) + base * env * metal * 0.85 * mix(0.35, 1.0, min(k, 1.0)) + vec3<f32>(rim);
    if (trans > 0.0) {
        // under the surface (the mock-up D3's clay, Romain 22 nov., 10 h 32
        // and 11 h 18: "c'est l'inverse le fresnel… pas blanc sur les
        // bords mais plus sombre"): the light that went in comes out where
        // the surface faces the eye, so the middle glows, and the shade is
        // lifted in a deeper tint of the colour (its hue at full
        // strength); towards the outline the light crosses more of it and
        // comes out deeper and darker, a fresnel turned round
        let top = max(max(base.r, base.g), max(base.b, 1e-3));
        let deep = base * (base / top);
        let nv = max(dot(n, v), 0.0);
        let shade = 1.0 - clamp(dk, 0.0, 1.0);
        let inner = mix(base, vec3<f32>(top), 0.2) * pow(nv, 2.0) * (0.5 + 0.5 * sky);
        o.diff = o.diff + trans * (deep * shade * 0.10 + inner * 0.16);
        let edge = pow(1.0 - nv, 1.25);
        o.diff = mix(o.diff, deep * (0.20 + 0.22 * dk), clamp(edge * trans * 0.95, 0.0, 1.0));
    }
    o.spec = spec_col * spec + coat;
    return o;
}

fn shade(i: MOut) -> vec3<f32> {
    let l = light(i);
    return tone(l.diff + l.spec);
}

@fragment fn fs_mesh(i: MOut) -> @location(0) vec4<f32> {
    // a transparent material is drawn after, see-through (`glass`)
    if (i.face != 0xFFFFFFFFu && faces[i.face].alpha < 0.995) {
        discard;
    }
    // a surface with no thickness is seen from both sides: light the side facing the eye
    var j = i;
    j.nrm = bevelled(j.nrm, j.wpos, j.face);
    if (dot(j.nrm, u.eye.xyz - j.wpos) < 0.0) { j.nrm = -j.nrm; }
    return vec4<f32>(shade(j), 1.0);
}

// a transparent material (Romain, 20 nov., 15 h 42): its faces turned
// away from the eye first, then those facing it, blended over what the
// opaque faces left (premultiplied: the highlights stay bright); denser at
// grazing angles, as glass is
fn glass(i: MOut, front: bool) -> vec4<f32> {
    if (i.face == 0xFFFFFFFFu) {
        discard;
    }
    let fc = faces[i.face];
    if (fc.alpha >= 0.995) {
        discard;
    }
    var j = i;
    let facing = dot(j.nrm, u.eye.xyz - j.wpos) >= 0.0;
    if (facing != front) {
        discard;
    }
    if (!facing) { j.nrm = -j.nrm; }
    let l = light(j);
    let nv = abs(dot(normalize(j.nrm), normalize(u.eye.xyz - j.wpos)));
    var a = fc.alpha + (1.0 - fc.alpha) * pow(1.0 - nv, 3.0) * 0.55;
    if (!front) {
        a = a * 0.7;
    }
    let body = tone(l.diff + l.spec);
    let hl = tone(l.spec);
    return vec4<f32>(body * a + hl * (1.0 - a), a);
}

@fragment fn fs_glass_back(i: MOut) -> @location(0) vec4<f32> {
    return glass(i, false);
}

@fragment fn fs_glass_front(i: MOut) -> @location(0) vec4<f32> {
    return glass(i, true);
}

// X-ray: the part's nearest layer see-through, a little denser at its
// outline, so the scan behind it shows
@fragment fn fs_xray(i: MOut) -> @location(0) vec4<f32> {
    var j = i;
    if (dot(j.nrm, u.eye.xyz - j.wpos) < 0.0) { j.nrm = -j.nrm; }
    let n = normalize(j.nrm);
    let v = normalize(u.eye.xyz - j.wpos);
    let edge = pow(1.0 - abs(dot(n, v)), 2.0);
    return vec4<f32>(shade(j), mix(0.38, 0.7, edge));
}

// the reference seen through (Ghost): faint face on, denser at its outline
@fragment fn fs_ref_ghost(i: MOut) -> @location(0) vec4<f32> {
    let n = normalize(i.nrm);
    let v = normalize(u.eye.xyz - i.wpos);
    let edge = pow(1.0 - abs(dot(n, v)), 2.0);
    return vec4<f32>(shade(i), mix(u.refc.a, min(u.refc.a * 3.0, 0.8), edge));
}

// ----------------------------------------------------------------- lines

struct LIn {
    @location(0) pos: vec3<f32>,
    @location(1) other: vec3<f32>,
    @location(2) col: vec4<f32>,
    @location(3) flags: vec4<f32>,
};
struct LOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) col: vec4<f32>,
    // signed distance across the line (px), half width
    @location(1) @interpolate(linear) across: vec2<f32>,
    // 1: drawn where it is seen only (never through the part)
    @location(2) @interpolate(flat) front: f32,
};

// pulled a little towards the eye so a line wins over the faces it lies on:
// by about three pixels' worth at its depth (it was 0.03 mm + 0.4 % of the
// distance, about ten pixels: an edge just behind a face near its outline
// showed through it; Romain 20 nov., 9 h 30)
fn pulled(p: vec3<f32>) -> vec4<f32> {
    let d = u.eye.xyz - p;
    let dist = length(d);
    let z = max(dot(p - u.eye.xyz, u.fwd.xyz), 1e-3);
    let px = 2.0 * z * u.eye.w / max(u.view.y, 1.0);
    return project(p + d / max(dist, 1e-6) * (0.005 + 3.0 * px));
}

// a segment is a quad `width` pixels wide plus one pixel of fringe on each
// side: each corner holds its own end (pos), the other end, its side
// (flags.x) and whether it is the far end (flags.y); flags.z scales the width
@vertex fn vs_line(i: LIn) -> LOut {
    var o: LOut;
    let a = pulled(i.pos);
    let b = pulled(i.other);
    let size = u.view.xy;
    var dir = (b.xy / b.w - a.xy / a.w) * size;
    if (dot(dir, dir) < 1e-10) {
        dir = vec2<f32>(1.0, 0.0);
    }
    dir = normalize(dir) * select(1.0, -1.0, i.flags.y > 0.5);
    let side = i.flags.x * 2.0 - 1.0;
    let half = u.params.z * 0.5 * max(i.flags.z * 4.0, 0.25);
    let reach = side * (half + 1.0);
    let off = vec2<f32>(-dir.y, dir.x) * reach * 2.0 / size;
    o.clip = vec4<f32>(a.xy + off * a.w, a.z, a.w);
    o.col = i.col;
    o.across = vec2<f32>(reach, half);
    o.front = i.flags.w;
    return o;
}

@fragment fn fs_line(i: LOut) -> @location(0) vec4<f32> {
    let cover = clamp(i.across.y + 0.5 - abs(i.across.x), 0.0, 1.0);
    return vec4<f32>(i.col.rgb, i.col.a * cover);
}

// the hidden part of an outline, seen through the part
@fragment fn fs_line_hidden(i: LOut) -> @location(0) vec4<f32> {
    if (i.front > 0.5) {
        discard;
    }
    let cover = clamp(i.across.y + 0.5 - abs(i.across.x), 0.0, 1.0);
    return vec4<f32>(i.col.rgb, i.col.a * cover * 0.32);
}
"#;

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct MeshVertex {
    pub pos: [f32; 3],
    pub nrm: [f32; 3],
    pub face: u32,
    /// The distance to the reference mesh (mm, + outside it), `NO_DEV`
    /// when none.
    pub dev: f32,
}

/// A vertex with no distance to the reference (not coloured).
pub const NO_DEV: f32 = 1e9;

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub struct LineVertex {
    pub pos: [f32; 3],
    pub other: [f32; 3],
    pub col: [u8; 4],
    /// side, far end, width (× 1/4 of the base width: 64 = base), 255:
    /// drawn where it is seen only (`front_only`)
    pub flags: [u8; 4],
}

/// Lines drawn where they are seen only, never through the part (the
/// Poly tab's wires and picked edges, Softimage's look: an object is not
/// see-through).
pub fn front_only(v: &mut [LineVertex]) {
    for x in v {
        x.flags[3] = 255;
    }
}

/// Quads of the polylines (`col` sRGB + opacity, `width` × the base width).
pub fn line_vertices(lines: &[Vec<[f32; 3]>], col: [u8; 4], width: f32, out: &mut Vec<LineVertex>) {
    let w = (width * 64.0).round().clamp(1.0, 255.0) as u8;
    for l in lines {
        for s in l.windows(2) {
            let (p, q) = (s[0], s[1]);
            let v = |at: [f32; 3], other: [f32; 3], side: u8, far: u8| LineVertex { pos: at, other, col, flags: [side, far, w, 0] };
            let (p0, p1, q0, q1) = (v(p, q, 0, 0), v(p, q, 255, 0), v(q, p, 0, 255), v(q, p, 255, 255));
            out.extend_from_slice(&[p0, p1, q1, p0, q1, q0]);
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
struct Uniforms {
    eye: [f32; 4],
    fwd: [f32; 4],
    right: [f32; 4],
    up: [f32; 4],
    view: [f32; 4],
    params: [f32; 4],
    sel: [f32; 4],
    hover: [f32; 4],
    base: [f32; 4],
    misc: [f32; 4],
    refc: [f32; 4],
}

/// Face flags read by the shader.
pub const FACE_SELECTED: u32 = 1;
pub const FACE_HOVERED: u32 = 2;
/// A surface with no thickness (drawn a little towards the eye).
pub const FACE_SHEET: u32 = 4;

/// One face as the shader reads it: its material (linear colour) and flags.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, bytemuck::Pod, bytemuck::Zeroable)]
pub struct FaceGpu {
    pub color: [f32; 3],
    pub flags: u32,
    pub metal: f32,
    pub rough: f32,
    /// The highlights' strength, 0..1 (0.5 as the balls come).
    pub spec: f32,
    /// Opacity (below 1: drawn see-through after the opaque faces).
    pub alpha: f32,
}

/// sRGB 0..1 to linear.
pub fn linear(c: [f32; 3]) -> [f32; 3] {
    c.map(lin)
}

/// An SDF object raymarched: its scene's program, the box it fills in its
/// own space, its frame to the world, its first face slot and how many.
pub struct SdfDraw {
    pub world: glam::Mat4,
    pub code: Vec<[f32; 4]>,
    pub aux: Vec<[f32; 4]>,
    pub lo: [f32; 3],
    pub hi: [f32; 3],
    pub slot: u32,
    pub slots: u32,
    /// Its grid of bricks (`forme_core::bricks`), when one was made for
    /// this program.
    pub bricks: Option<std::sync::Arc<forme_core::bricks::Bricks>>,
}

#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
struct ObjUniforms {
    m: [[f32; 4]; 4],
    inv: [[f32; 4]; 4],
    lo: [f32; 4],
    hi: [f32; 4],
    info: [f32; 4],
    tiles: [f32; 4],
    glo: [f32; 4],
    gdim: [f32; 4],
    rlo: [f32; 4],
    rdim: [f32; 4],
    roff: [f32; 4],
}

/// One SDF object on the GPU: its uniforms, its program (the whole one,
/// then each tile's), its tiles, its grid of bricks, their bind group.
struct SdfGpu {
    world: glam::Mat4,
    tape: Option<forme_core::tape::Tape>,
    code: Vec<[f32; 4]>,
    u: ObjUniforms,
    ub: wgpu::Buffer,
    code_buf: wgpu::Buffer,
    aux_buf: wgpu::Buffer,
    tile_buf: wgpu::Buffer,
    cells_buf: wgpu::Buffer,
    bricks_buf: wgpu::Buffer,
    rdata_buf: wgpu::Buffer,
    bind: wgpu::BindGroup,
    /// The view and settings its tiles were made for.
    key: Option<u64>,
    /// With regions (a big object): the boxes of its blocks of regions with
    /// links, which the tiles project (no program per tile then).
    rboxes: Option<Vec<(glam::Vec3, glam::Vec3)>>,
}

/// A tile's side, in the view's pixels.
const SDF_TILE: f32 = 32.0;
/// At most this many different programs for the tiles of one object (the
/// others run the whole program).
const SDF_VARIANTS: usize = 1024;

/// An object of at least this many shapes is raymarched by regions
/// (`forme_core::tape::Regions`, made once per program) rather than by a
/// program per tile of the view (made at each view; past `SDF_VARIANTS`
/// different ones, its tiles ran the whole program).
pub const SDF_REGIONS_FROM: usize = 32;

/// Regions along a block projected for the tiles.
const SDF_REGION_BLOCK: u32 = 4;

/// Where a box of the scene (its frame `world`) is seen: the tiles its
/// projection covers (x0, y0, x1, y1), the stretch of rays from the eye
/// that can be in it (from, to); None when it is off the view.
fn tile_span(lo: glam::Vec3, hi: glam::Vec3, world: glam::Mat4, view: &View, side: f32, pad: f32, nx: u32, ny: u32) -> Option<([u32; 4], f32, f32)> {
    use glam::Vec3;
    let (fwd, right, up) = view.basis();
    let t = (view.fov_y * 0.5).tan();
    let half_h = view.size[1] * 0.5;
    let mut wlo = Vec3::splat(f32::MAX);
    let mut whi = Vec3::splat(f32::MIN);
    let mut r = [f32::MAX, f32::MAX, f32::MIN, f32::MIN];
    let mut whole = false;
    for i in 0..8 {
        let c = Vec3::new(if i & 1 == 0 { lo.x } else { hi.x }, if i & 2 == 0 { lo.y } else { hi.y }, if i & 4 == 0 { lo.z } else { hi.z });
        let w = world.transform_point3(c);
        wlo = wlo.min(w);
        whi = whi.max(w);
        let d = w - view.eye;
        let z = d.dot(fwd);
        if z <= 1e-3 {
            whole = true;
            continue;
        }
        let x = view.principal[0] + d.dot(right) / (z * t) * half_h;
        let y = view.principal[1] - d.dot(up) / (z * t) * half_h;
        r = [r[0].min(x), r[1].min(y), r[2].max(x), r[3].max(y)];
    }
    if whole {
        r = [0.0, 0.0, view.size[0], view.size[1]];
    }
    let r = [r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad];
    if r[2] < 0.0 || r[3] < 0.0 || r[0] > view.size[0] || r[1] > view.size[1] {
        return None;
    }
    let tx = |x: f32| ((x / side).floor().max(0.0) as u32).min(nx - 1);
    let ty = |y: f32| ((y / side).floor().max(0.0) as u32).min(ny - 1);
    // the stretch of any ray from the eye that can be in its box
    let q = view.eye.clamp(wlo, whi);
    let dn = (q - view.eye).length();
    let mut df = 0.0f32;
    for i in 0..8 {
        let c = Vec3::new(if i & 1 == 0 { wlo.x } else { whi.x }, if i & 2 == 0 { wlo.y } else { whi.y }, if i & 4 == 0 { wlo.z } else { whi.z });
        df = df.max((c - view.eye).length());
    }
    Some(([tx(r[0]), ty(r[1]), tx(r[2]), ty(r[3])], dn, df))
}

/// The view's tiles for an object raymarched by regions: per tile
/// `[0 (−1: nothing there), from, to]`, from the boxes of its blocks of
/// regions with links (`Regions::boxes`).
pub fn sdf_tiles_boxes(boxes: &[(glam::Vec3, glam::Vec3)], world: glam::Mat4, view: &View, side: f32, pad: f32) -> (Vec<[f32; 4]>, u32, u32) {
    let nx = (view.size[0] / side).ceil().max(1.0) as u32;
    let ny = (view.size[1] / side).ceil().max(1.0) as u32;
    let n = (nx * ny) as usize;
    let mut near = vec![f32::MAX; n];
    let mut far = vec![-1.0f32; n];
    for (lo, hi) in boxes {
        let Some((t, dn, df)) = tile_span(*lo, *hi, world, view, side, pad, nx, ny) else { continue };
        for y in t[1]..=t[3] {
            for x in t[0]..=t[2] {
                let i = (y * nx + x) as usize;
                near[i] = near[i].min(dn);
                far[i] = far[i].max(df);
            }
        }
    }
    let tiles = (0..n).map(|i| if far[i] < 0.0 { [-1.0, 0.0, 0.0, 0.0] } else { [0.0, near[i], far[i], 0.0] }).collect();
    (tiles, nx, ny)
}

/// The view cut in tiles of `side` pixels (`nx` × `ny`), and for each the
/// shapes of the program whose boxes, grown by their reach, its rays can
/// meet (Keeter's tape simplification, with boxes for intervals): the
/// programs that leave the others out, written after `code` (`extra`), and
/// per tile `[its program's start in vec4 rows (−1: nothing there), from,
/// to]`, the stretch of its rays (world mm from the eye) the kept shapes
/// lie in. `pad`: pixels added round each shape (a ray's samples).
pub fn sdf_tiles(tape: &forme_core::tape::Tape, code: &[[f32; 4]], world: glam::Mat4, view: &View, side: f32, pad: f32) -> (Vec<[f32; 4]>, Vec<[f32; 4]>, u32, u32) {
    use glam::Vec3;
    let nx = (view.size[0] / side).ceil().max(1.0) as u32;
    let ny = (view.size[1] / side).ceil().max(1.0) as u32;
    let n = (nx * ny) as usize;
    let nb = tape.bounds.len();
    let words = nb.div_ceil(64).max(1);
    let mut bits = vec![0u64; n * words];
    let mut near = vec![f32::MAX; n];
    let mut far = vec![0.0f32; n];
    for (k, b) in tape.bounds.iter().enumerate() {
        let g = Vec3::splat(b.pad + tape.reach + 0.5);
        let Some((t, dn, df)) = tile_span(b.lo - g, b.hi + g, world, view, side, pad, nx, ny) else { continue };
        for y in t[1]..=t[3] {
            for x in t[0]..=t[2] {
                let i = (y * nx + x) as usize;
                bits[i * words + k / 64] |= 1 << (k % 64);
                near[i] = near[i].min(dn);
                far[i] = far[i].max(df);
            }
        }
    }
    let all: Vec<u64> = (0..words).map(|w| if (w + 1) * 64 <= nb { u64::MAX } else if w * 64 < nb { (1u64 << (nb - w * 64)) - 1 } else { 0 }).collect();
    let mut extra: Vec<[f32; 4]> = vec![];
    let mut seen: std::collections::HashMap<&[u64], f32> = std::collections::HashMap::new();
    let mut tiles = Vec::with_capacity(n);
    for i in 0..n {
        let set = &bits[i * words..(i + 1) * words];
        let (from, to) = if tape.unbounded { (0.0, 1e30) } else { (near[i], far[i]) };
        let start = if set == all.as_slice() {
            0.0
        } else if let Some(s) = seen.get(set) {
            *s
        } else {
            let keep = |k: usize| set[k / 64] >> (k % 64) & 1 == 1;
            let s = if tape.is_empty(&keep) {
                -1.0
            } else if seen.len() >= SDF_VARIANTS || extra.len() > 1 << 20 {
                0.0
            } else {
                let s = (code.len() + extra.len()) as f32;
                tape.emit(code, &keep, &mut extra);
                s
            };
            seen.insert(set, s);
            s
        };
        // (a tile left with the whole program still meets only its shapes)
        tiles.push(if start < 0.0 { [-1.0, 0.0, 0.0, 0.0] } else { [start, from, to, 0.0] });
    }
    (extra, tiles, nx, ny)
}

/// The capture harness: the raymarched SDF objects drawn as their count of
/// field evaluations per pixel (blue few, red many).
pub static SDF_HEAT: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// The capture harness: every tile runs the whole program (to compare).
pub static SDF_NO_TILES: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
/// The capture harness: no regions, the tiles' programs for every object
/// (to compare).
pub static SDF_NO_REGIONS: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
/// The capture harness: the grids of bricks left out (to compare).
pub static SDF_NO_BRICKS: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// The raymarcher's march length, in field evaluations.
const SDF_STEPS: f32 = 160.0;

/// An SDF object's bind group: its uniforms, program, aux, tiles, grid,
/// regions.
fn sdf_bind(device: &wgpu::Device, layout: &wgpu::BindGroupLayout, b: [&wgpu::Buffer; 7]) -> wgpu::BindGroup {
    let entries: Vec<wgpu::BindGroupEntry> = b.iter().enumerate().map(|(i, b)| wgpu::BindGroupEntry { binding: i as u32, resource: b.as_entire_binding() }).collect();
    device.create_bind_group(&wgpu::BindGroupDescriptor { label: Some("sdf-object-bg"), layout, entries: &entries })
}

/// `bytes` written at the start of `buf`; a bigger buffer made first when it
/// does not fit (true: the bind group must be made again). What follows the
/// bytes in the buffer is left: zeros or older rows no tile points to.
fn write_grow(device: &wgpu::Device, queue: &wgpu::Queue, buf: &mut wgpu::Buffer, label: &str, bytes: &[u8]) -> bool {
    let mut grown = false;
    if (bytes.len() as u64) > buf.size() {
        let size = (bytes.len() as u64 * 3 / 2).next_multiple_of(256);
        *buf = device.create_buffer(&wgpu::BufferDescriptor { label: Some(label), size, usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        grown = true;
    }
    if !bytes.is_empty() {
        queue.write_buffer(buf, 0, bytes);
    }
    grown
}

/// Reference images: a picture on a quad of four world corners, its
/// opacity, flipped left to right (after the view's shader, for `project`).
const IMG_SHADER: &str = r#"
struct ImgU {
    c0: vec4<f32>,
    c1: vec4<f32>,
    c2: vec4<f32>,
    c3: vec4<f32>,
    k: vec4<f32>,        // opacity, flipped
};
@group(1) @binding(0) var<uniform> iu: ImgU;
@group(1) @binding(1) var itex: texture_2d<f32>;
@group(1) @binding(2) var isamp: sampler;
struct IOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) uv: vec2<f32>,
};
@vertex fn vs_img(@builtin(vertex_index) vi: u32) -> IOut {
    var idx = array<u32, 6>(0u, 1u, 2u, 0u, 2u, 3u);
    let k = idx[vi];
    var p = iu.c3.xyz;
    var uv = vec2<f32>(0.0, 0.0);
    if (k == 0u) {
        p = iu.c0.xyz;
        uv = vec2<f32>(0.0, 1.0);
    } else if (k == 1u) {
        p = iu.c1.xyz;
        uv = vec2<f32>(1.0, 1.0);
    } else if (k == 2u) {
        p = iu.c2.xyz;
        uv = vec2<f32>(1.0, 0.0);
    }
    if (iu.k.y > 0.5) {
        uv.x = 1.0 - uv.x;
    }
    var o: IOut;
    o.clip = project(p);
    o.uv = uv;
    return o;
}
@fragment fn fs_img(i: IOut) -> @location(0) vec4<f32> {
    let c = textureSample(itex, isamp, i.uv);
    return vec4<f32>(c.rgb, c.a * iu.k.x);
}
"#;

/// A reference image as drawn: its picture (kept by the renderer under
/// `key`), its corners (bottom left, bottom right, top right, top left as
/// seen), its opacity, drawn over the part or behind it, flipped.
pub struct ImageDraw {
    pub key: u64,
    pub pixels: std::sync::Arc<crate::images::Pixels>,
    pub corners: [[f32; 3]; 4],
    pub opacity: f32,
    pub over: bool,
    pub flip: bool,
}

struct ImgGpu {
    key: u64,
    ub: wgpu::Buffer,
    bind: wgpu::BindGroup,
    corners: [[f32; 3]; 4],
    over: bool,
}

/// Edge line width in points (`Frame::points_to_px` makes pixels of it).
const LINE_PT: f32 = 1.1;
const DEPTH: wgpu::TextureFormat = wgpu::TextureFormat::Depth32Float;
pub const MSAA: u32 = 4;

/// What one image shows, besides the buffers already uploaded.
pub struct Frame<'a> {
    pub view: View,
    pub points_to_px: f32,
    pub light: bool,
    /// The Studio interface: its soft studio background (`fs_bg`).
    pub studio: bool,
    pub grid: bool,
    pub origin: bool,
    /// Part colour (sRGB 0..1).
    pub base: [f32; 3],
    /// Selection and pre-selection tints (sRGB 0..1) and their strength.
    pub sel: ([f32; 3], f32),
    pub hover: ([f32; 3], f32),
    /// The reference mesh: not drawn, solid, or see-through (Ghost); its
    /// colour (sRGB 0..1).
    pub reference: RefDraw,
    pub ref_color: [f32; 3],
    /// X-ray: the part see-through (its nearest layer), what is behind it shown.
    pub xray: bool,
    /// The part coloured by its distance to the reference: the range and
    /// the tolerance (mm).
    pub deviation: Option<(f32, f32)>,
    /// The raymarch's resolution: 1 every pixel, 2 or 4 one in 2 or 4.
    pub sdf_scale: u32,
    pub paint: &'a [egui::ClippedPrimitive],
    pub textures: &'a mut egui::TexturesDelta,
}

/// How the reference mesh is drawn.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RefDraw {
    Hidden,
    Solid,
    Ghost,
}

/// The raymarch's own targets at 1 / scale of the view's size, and the bind
/// group that reads them.
struct LowTargets {
    size: [u32; 2],
    color: wgpu::TextureView,
    z: wgpu::TextureView,
    depth: wgpu::TextureView,
    bind: wgpu::BindGroup,
}

struct Targets {
    size: [u32; 2],
    color: wgpu::TextureView,
    depth: wgpu::TextureView,
}

struct Buf {
    buf: Option<wgpu::Buffer>,
    count: u32,
    cap: u64,
}

impl Buf {
    fn new() -> Buf {
        Buf { buf: None, count: 0, cap: 0 }
    }
    fn upload(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, bytes: &[u8], count: u32, label: &str) {
        self.count = count;
        if bytes.is_empty() {
            return;
        }
        if self.buf.is_none() || self.cap < bytes.len() as u64 {
            let cap = (bytes.len() as u64).next_power_of_two().max(1024);
            self.buf = Some(device.create_buffer(&wgpu::BufferDescriptor { label: Some(label), size: cap, usage: wgpu::BufferUsages::VERTEX | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false }));
            self.cap = cap;
        }
        queue.write_buffer(self.buf.as_ref().unwrap(), 0, bytes);
    }
}

pub struct Renderer {
    format: wgpu::TextureFormat,
    layout: wgpu::BindGroupLayout,
    bg: wgpu::RenderPipeline,
    mesh: wgpu::RenderPipeline,
    lines: wgpu::RenderPipeline,
    over_hidden: wgpu::RenderPipeline,
    over_visible: wgpu::RenderPipeline,
    /// The reference: solid (pushed back a little in depth, so the part's
    /// faces laid on it win), its depth alone, and seen through.
    ref_solid: wgpu::RenderPipeline,
    ref_depth: wgpu::RenderPipeline,
    ref_ghost: wgpu::RenderPipeline,
    /// X-ray: the part's depth, then its colour see-through.
    xray_depth: wgpu::RenderPipeline,
    xray: wgpu::RenderPipeline,
    /// Transparent materials: their back faces, then their front faces.
    glass_back: wgpu::RenderPipeline,
    glass_front: wgpu::RenderPipeline,
    /// SDF objects raymarched: the pipeline, its object layout, the objects.
    sdf: wgpu::RenderPipeline,
    sdf_layout: wgpu::BindGroupLayout,
    sdf_objs: Vec<SdfGpu>,
    sdf_bounds: Option<([f32; 3], [f32; 3])>,
    /// The raymarch at a lower resolution: its pipeline (colour and depth
    /// into their own targets), the pass that scales it up, its targets.
    sdf_low: wgpu::RenderPipeline,
    sdf_up: wgpu::RenderPipeline,
    sdf_up_layout: wgpu::BindGroupLayout,
    sdf_up_k: wgpu::Buffer,
    low: Option<LowTargets>,
    /// Some face has a transparent material.
    glass: bool,
    uniforms: wgpu::Buffer,
    faces: wgpu::Buffer,
    faces_cap: u64,
    /// The Bevel modifier drawn only (`bevel_look`): per face slot, and its
    /// segments (in vec4s).
    bevf: wgpu::Buffer,
    bevf_cap: u64,
    bevs: wgpu::Buffer,
    bevs_cap: u64,
    bind: wgpu::BindGroup,
    mesh_buf: Buf,
    edge_buf: Buf,
    over_buf: Buf,
    ref_buf: Buf,
    /// Bounds of what is uploaded (depth range).
    mesh_bounds: Option<([f32; 3], [f32; 3])>,
    over_bounds: Option<([f32; 3], [f32; 3])>,
    ref_bounds: Option<([f32; 3], [f32; 3])>,
    targets: Option<Targets>,
    /// Reference images: behind the part (depth tested) and over it, their
    /// layout, sampler, and the ones uploaded (a texture each, by key).
    img_back: wgpu::RenderPipeline,
    img_over: wgpu::RenderPipeline,
    img_layout: wgpu::BindGroupLayout,
    img_sampler: wgpu::Sampler,
    imgs: Vec<ImgGpu>,
    img_tex: std::collections::HashMap<u64, wgpu::TextureView>,
    pub egui: egui_wgpu::Renderer,
}

fn bounds_of<'a>(pts: impl Iterator<Item = &'a [f32; 3]>) -> Option<([f32; 3], [f32; 3])> {
    let mut lo = [f32::MAX; 3];
    let mut hi = [f32::MIN; 3];
    let mut any = false;
    for p in pts {
        any = true;
        for k in 0..3 {
            lo[k] = lo[k].min(p[k]);
            hi[k] = hi[k].max(p[k]);
        }
    }
    any.then_some((lo, hi))
}

fn lin(c: f32) -> f32 {
    c.max(0.0).powf(2.2)
}

impl Renderer {
    pub fn new(device: &wgpu::Device, format: wgpu::TextureFormat) -> Renderer {
        let module = device.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("nurbs-view"), source: wgpu::ShaderSource::Wgsl(SHADER.into()) });
        let layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("view-layout"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
                    ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
                    ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Storage { read_only: true }, has_dynamic_offset: false, min_binding_size: None },
                    count: None,
                },
                // the Bevel modifier drawn only (`bevel_look`): per face, per segment
                wgpu::BindGroupLayoutEntry {
                    binding: 2,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Storage { read_only: true }, has_dynamic_offset: false, min_binding_size: None },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 3,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Storage { read_only: true }, has_dynamic_offset: false, min_binding_size: None },
                    count: None,
                },
            ],
        });
        let uniforms = device.create_buffer(&wgpu::BufferDescriptor { label: Some("view-uniforms"), size: std::mem::size_of::<Uniforms>() as u64, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        let faces_cap = 1024u64;
        let faces = device.create_buffer(&wgpu::BufferDescriptor { label: Some("faces"), size: faces_cap * std::mem::size_of::<FaceGpu>() as u64, usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        let vec4s = |label: &str, n: u64| device.create_buffer(&wgpu::BufferDescriptor { label: Some(label), size: n * 16, usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        let (bevf, bevs) = (vec4s("bevel-faces", 64), vec4s("bevel-segs", 64));
        let bind = Self::bind_group(device, &layout, &uniforms, &faces, &bevf, &bevs);
        let storage = |binding: u32| wgpu::BindGroupLayoutEntry {
            binding,
            visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
            ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Storage { read_only: true }, has_dynamic_offset: false, min_binding_size: None },
            count: None,
        };
        let frag_storage = |binding: u32| wgpu::BindGroupLayoutEntry {
            binding,
            visibility: wgpu::ShaderStages::FRAGMENT,
            ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Storage { read_only: true }, has_dynamic_offset: false, min_binding_size: None },
            count: None,
        };
        let sdf_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("sdf-object-layout"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::VERTEX_FRAGMENT,
                    ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None },
                    count: None,
                },
                storage(1),
                storage(2),
                frag_storage(3),
                frag_storage(4),
                frag_storage(5),
                frag_storage(6),
            ],
        });
        let pl = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: Some("view-pl"), bind_group_layouts: &[Some(&layout)], immediate_size: 0 });
        let ms = wgpu::MultisampleState { count: MSAA, mask: !0, alpha_to_coverage_enabled: false };
        let depth = |write: bool, cmp: wgpu::CompareFunction| {
            Some(wgpu::DepthStencilState { format: DEPTH, depth_write_enabled: Some(write), depth_compare: Some(cmp), stencil: Default::default(), bias: Default::default() })
        };
        let pushed = |write: bool| {
            Some(wgpu::DepthStencilState {
                format: DEPTH,
                depth_write_enabled: Some(write),
                depth_compare: Some(wgpu::CompareFunction::Less),
                stencil: Default::default(),
                bias: wgpu::DepthBiasState { constant: 8, slope_scale: 1.5, clamp: 0.0 },
            })
        };
        let mesh_attrs = wgpu::vertex_attr_array![0 => Float32x3, 1 => Float32x3, 2 => Uint32, 3 => Float32];
        let line_attrs = wgpu::vertex_attr_array![0 => Float32x3, 1 => Float32x3, 2 => Unorm8x4, 3 => Unorm8x4];
        let pipeline_mask = |label: &str, vs: &str, fs: &str, attrs: Option<(&[wgpu::VertexAttribute], u64)>, blend: Option<wgpu::BlendState>, ds: Option<wgpu::DepthStencilState>, write_mask: wgpu::ColorWrites| {
            let layouts: Vec<Option<wgpu::VertexBufferLayout>> = match attrs {
                Some((a, stride)) => vec![Some(wgpu::VertexBufferLayout { array_stride: stride, step_mode: wgpu::VertexStepMode::Vertex, attributes: a })],
                None => vec![],
            };
            device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
                label: Some(label),
                layout: Some(&pl),
                vertex: wgpu::VertexState { module: &module, entry_point: Some(vs), buffers: &layouts, compilation_options: Default::default() },
                fragment: Some(wgpu::FragmentState { module: &module, entry_point: Some(fs), targets: &[Some(wgpu::ColorTargetState { format, blend, write_mask })], compilation_options: Default::default() }),
                primitive: wgpu::PrimitiveState::default(),
                depth_stencil: ds,
                multisample: ms,
                multiview_mask: None,
                cache: None,
            })
        };
        let pipeline = |label: &str, vs: &str, fs: &str, attrs: Option<(&[wgpu::VertexAttribute], u64)>, blend: Option<wgpu::BlendState>, ds: Option<wgpu::DepthStencilState>| pipeline_mask(label, vs, fs, attrs, blend, ds, wgpu::ColorWrites::ALL);
        let mstride = std::mem::size_of::<MeshVertex>() as u64;
        let lstride = std::mem::size_of::<LineVertex>() as u64;
        let alpha = Some(wgpu::BlendState::ALPHA_BLENDING);
        let bg = pipeline("background", "vs_bg", "fs_bg", None, None, depth(false, wgpu::CompareFunction::Always));
        let mesh = pipeline("mesh", "vs_mesh", "fs_mesh", Some((&mesh_attrs, mstride)), None, depth(true, wgpu::CompareFunction::Less));
        let lines = pipeline("edges", "vs_line", "fs_line", Some((&line_attrs, lstride)), alpha, depth(false, wgpu::CompareFunction::LessEqual));
        let over_hidden = pipeline("outline-hidden", "vs_line", "fs_line_hidden", Some((&line_attrs, lstride)), alpha, depth(false, wgpu::CompareFunction::Greater));
        let over_visible = pipeline("outline", "vs_line", "fs_line", Some((&line_attrs, lstride)), alpha, depth(false, wgpu::CompareFunction::LessEqual));
        let ref_solid = pipeline("reference", "vs_mesh", "fs_mesh", Some((&mesh_attrs, mstride)), None, pushed(true));
        let ref_depth = pipeline_mask("reference-depth", "vs_mesh", "fs_mesh", Some((&mesh_attrs, mstride)), None, pushed(true), wgpu::ColorWrites::empty());
        let ref_ghost = pipeline("reference-ghost", "vs_mesh", "fs_ref_ghost", Some((&mesh_attrs, mstride)), alpha, depth(false, wgpu::CompareFunction::LessEqual));
        let xray_depth = pipeline_mask("xray-depth", "vs_mesh", "fs_mesh", Some((&mesh_attrs, mstride)), None, depth(true, wgpu::CompareFunction::Less), wgpu::ColorWrites::empty());
        let xray = pipeline("xray", "vs_mesh", "fs_xray", Some((&mesh_attrs, mstride)), alpha, depth(false, wgpu::CompareFunction::LessEqual));
        let pre = Some(wgpu::BlendState::PREMULTIPLIED_ALPHA_BLENDING);
        let glass_back = pipeline("glass-back", "vs_mesh", "fs_glass_back", Some((&mesh_attrs, mstride)), pre, depth(false, wgpu::CompareFunction::LessEqual));
        let glass_front = pipeline("glass-front", "vs_mesh", "fs_glass_front", Some((&mesh_attrs, mstride)), pre, depth(false, wgpu::CompareFunction::LessEqual));
        // the raymarcher: the view's shader with the SDF interpreter after it
        let sdf_module = device.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("sdf-ray"), source: wgpu::ShaderSource::Wgsl(format!("{SHADER}\n{}", include_str!("sdf_ray.wgsl")).into()) });
        let sdf_pl = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: Some("sdf-pl"), bind_group_layouts: &[Some(&layout), Some(&sdf_layout)], immediate_size: 0 });
        let sdf = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("sdf"),
            layout: Some(&sdf_pl),
            vertex: wgpu::VertexState { module: &sdf_module, entry_point: Some("vs_sdf"), buffers: &[], compilation_options: Default::default() },
            fragment: Some(wgpu::FragmentState { module: &sdf_module, entry_point: Some("fs_sdf"), targets: &[Some(wgpu::ColorTargetState { format, blend: None, write_mask: wgpu::ColorWrites::ALL })], compilation_options: Default::default() }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: depth(true, wgpu::CompareFunction::Less),
            multisample: ms,
            multiview_mask: None,
            cache: None,
        });
        // the raymarch at a lower resolution, then scaled up
        let sdf_low = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("sdf-low"),
            layout: Some(&sdf_pl),
            vertex: wgpu::VertexState { module: &sdf_module, entry_point: Some("vs_sdf"), buffers: &[], compilation_options: Default::default() },
            fragment: Some(wgpu::FragmentState {
                module: &sdf_module,
                entry_point: Some("fs_sdf_low"),
                targets: &[Some(wgpu::ColorTargetState { format, blend: None, write_mask: wgpu::ColorWrites::ALL }), Some(wgpu::ColorTargetState { format: wgpu::TextureFormat::R32Float, blend: None, write_mask: wgpu::ColorWrites::ALL })],
                compilation_options: Default::default(),
            }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: depth(true, wgpu::CompareFunction::Less),
            multisample: wgpu::MultisampleState::default(),
            multiview_mask: None,
            cache: None,
        });
        let tex_entry = |binding: u32| wgpu::BindGroupLayoutEntry {
            binding,
            visibility: wgpu::ShaderStages::FRAGMENT,
            ty: wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: false }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false },
            count: None,
        };
        let sdf_up_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("sdf-up-layout"),
            entries: &[
                tex_entry(0),
                tex_entry(1),
                wgpu::BindGroupLayoutEntry { binding: 2, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None }, count: None },
            ],
        });
        let up_module = device.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("sdf-up"), source: wgpu::ShaderSource::Wgsl(include_str!("sdf_up.wgsl").into()) });
        let up_pl = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: Some("sdf-up-pl"), bind_group_layouts: &[Some(&sdf_up_layout)], immediate_size: 0 });
        let sdf_up = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("sdf-up"),
            layout: Some(&up_pl),
            vertex: wgpu::VertexState { module: &up_module, entry_point: Some("vs_up"), buffers: &[], compilation_options: Default::default() },
            fragment: Some(wgpu::FragmentState { module: &up_module, entry_point: Some("fs_up"), targets: &[Some(wgpu::ColorTargetState { format, blend: None, write_mask: wgpu::ColorWrites::ALL })], compilation_options: Default::default() }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: depth(true, wgpu::CompareFunction::Less),
            multisample: ms,
            multiview_mask: None,
            cache: None,
        });
        let sdf_up_k = device.create_buffer(&wgpu::BufferDescriptor { label: Some("sdf-up-k"), size: 16, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
        // reference images
        let img_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("image-layout"),
            entries: &[
                wgpu::BindGroupLayoutEntry { binding: 0, visibility: wgpu::ShaderStages::VERTEX_FRAGMENT, ty: wgpu::BindingType::Buffer { ty: wgpu::BufferBindingType::Uniform, has_dynamic_offset: false, min_binding_size: None }, count: None },
                wgpu::BindGroupLayoutEntry { binding: 1, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Texture { sample_type: wgpu::TextureSampleType::Float { filterable: true }, view_dimension: wgpu::TextureViewDimension::D2, multisampled: false }, count: None },
                wgpu::BindGroupLayoutEntry { binding: 2, visibility: wgpu::ShaderStages::FRAGMENT, ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering), count: None },
            ],
        });
        let img_module = device.create_shader_module(wgpu::ShaderModuleDescriptor { label: Some("image"), source: wgpu::ShaderSource::Wgsl(format!("{SHADER}\n{IMG_SHADER}").into()) });
        let img_pl = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor { label: Some("image-pl"), bind_group_layouts: &[Some(&layout), Some(&img_layout)], immediate_size: 0 });
        let img_pipe = |label: &str, cmp: wgpu::CompareFunction| {
            device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
                label: Some(label),
                layout: Some(&img_pl),
                vertex: wgpu::VertexState { module: &img_module, entry_point: Some("vs_img"), buffers: &[], compilation_options: Default::default() },
                fragment: Some(wgpu::FragmentState { module: &img_module, entry_point: Some("fs_img"), targets: &[Some(wgpu::ColorTargetState { format, blend: Some(wgpu::BlendState::ALPHA_BLENDING), write_mask: wgpu::ColorWrites::ALL })], compilation_options: Default::default() }),
                primitive: wgpu::PrimitiveState::default(),
                depth_stencil: depth(false, cmp),
                multisample: ms,
                multiview_mask: None,
                cache: None,
            })
        };
        let img_back = img_pipe("image-behind", wgpu::CompareFunction::LessEqual);
        let img_over = img_pipe("image-over", wgpu::CompareFunction::Always);
        let img_sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("image-sampler"),
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            mipmap_filter: wgpu::MipmapFilterMode::Nearest,
            ..Default::default()
        });
        Renderer {
            img_back,
            img_over,
            img_layout,
            img_sampler,
            imgs: vec![],
            img_tex: Default::default(),
            sdf_low,
            sdf_up,
            sdf_up_layout,
            sdf_up_k,
            low: None,
            format,
            layout,
            bg,
            mesh,
            lines,
            over_hidden,
            over_visible,
            ref_solid,
            ref_depth,
            ref_ghost,
            xray_depth,
            xray,
            glass_back,
            glass_front,
            glass: false,
            sdf,
            sdf_layout,
            sdf_objs: vec![],
            sdf_bounds: None,
            uniforms,
            faces,
            faces_cap,
            bevf,
            bevf_cap: 64,
            bevs,
            bevs_cap: 64,
            bind,
            mesh_buf: Buf::new(),
            edge_buf: Buf::new(),
            over_buf: Buf::new(),
            ref_buf: Buf::new(),
            mesh_bounds: None,
            over_bounds: None,
            ref_bounds: None,
            targets: None,
            egui: egui_wgpu::Renderer::new(device, format, egui_wgpu::RendererOptions::default()),
        }
    }

    fn bind_group(device: &wgpu::Device, layout: &wgpu::BindGroupLayout, uniforms: &wgpu::Buffer, faces: &wgpu::Buffer, bevf: &wgpu::Buffer, bevs: &wgpu::Buffer) -> wgpu::BindGroup {
        device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("view-bg"),
            layout,
            entries: &[
                wgpu::BindGroupEntry { binding: 0, resource: uniforms.as_entire_binding() },
                wgpu::BindGroupEntry { binding: 1, resource: faces.as_entire_binding() },
                wgpu::BindGroupEntry { binding: 2, resource: bevf.as_entire_binding() },
                wgpu::BindGroupEntry { binding: 3, resource: bevs.as_entire_binding() },
            ],
        })
    }

    /// The Bevel modifier drawn only (`bevel_look::Look`): each face slot's
    /// [first segment, count, radius, 0] and the segments (3 rows each).
    /// Empty: none.
    pub fn upload_bevel(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, faces: &[[f32; 4]], segs: &[[f32; 4]]) {
        let mut rebind = false;
        let grow = |cap: &mut u64, buf: &mut wgpu::Buffer, n: usize, label: &str, rebind: &mut bool| {
            let n = n.max(1) as u64;
            if n > *cap {
                *cap = n.next_power_of_two();
                *buf = device.create_buffer(&wgpu::BufferDescriptor { label: Some(label), size: *cap * 16, usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
                *rebind = true;
            }
        };
        grow(&mut self.bevf_cap, &mut self.bevf, faces.len(), "bevel-faces", &mut rebind);
        grow(&mut self.bevs_cap, &mut self.bevs, segs.len(), "bevel-segs", &mut rebind);
        if rebind {
            self.bind = Self::bind_group(device, &self.layout, &self.uniforms, &self.faces, &self.bevf, &self.bevs);
        }
        if !faces.is_empty() {
            queue.write_buffer(&self.bevf, 0, bytemuck::cast_slice(faces));
        }
        if !segs.is_empty() {
            queue.write_buffer(&self.bevs, 0, bytemuck::cast_slice(segs));
        }
    }

    /// The part: triangles (each with its face index), and its edges.
    pub fn upload_part(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, verts: &[MeshVertex], edges: &[LineVertex]) {
        self.mesh_buf.upload(device, queue, bytemuck::cast_slice(verts), verts.len() as u32, "part-mesh");
        self.edge_buf.upload(device, queue, bytemuck::cast_slice(edges), edges.len() as u32, "part-edges");
        self.mesh_bounds = bounds_of(verts.iter().map(|v| &v.pos));
    }

    /// The reference mesh's triangles (empty: none).
    pub fn upload_reference(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, verts: &[MeshVertex]) {
        self.ref_buf.upload(device, queue, bytemuck::cast_slice(verts), verts.len() as u32, "reference");
        self.ref_bounds = bounds_of(verts.iter().map(|v| &v.pos));
    }

    /// Each face's material and state (FACE_SELECTED, FACE_HOVERED).
    pub fn upload_faces(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, flags: &[FaceGpu]) {
        let size = std::mem::size_of::<FaceGpu>() as u64;
        let n = flags.len().max(1) as u64;
        if n > self.faces_cap {
            self.faces_cap = n.next_power_of_two();
            self.faces = device.create_buffer(&wgpu::BufferDescriptor { label: Some("faces"), size: self.faces_cap * size, usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
            self.bind = Self::bind_group(device, &self.layout, &self.uniforms, &self.faces, &self.bevf, &self.bevs);
        }
        if !flags.is_empty() {
            queue.write_buffer(&self.faces, 0, bytemuck::cast_slice(flags));
        }
        self.glass = flags.iter().any(|f| f.alpha < 0.995);
    }

    /// The SDF objects raymarched (empty: none).
    pub fn upload_sdf(&mut self, device: &wgpu::Device, objs: Vec<SdfDraw>) {
        use wgpu::util::DeviceExt;
        self.sdf_objs.clear();
        let mut lo = [f32::MAX; 3];
        let mut hi = [f32::MIN; 3];
        for d in objs {
            let m = d.world;
            // the frame's smallest scale: a step in the scene's space is at
            // least that much in the world
            let smin = m.x_axis.truncate().length().min(m.y_axis.truncate().length()).min(m.z_axis.truncate().length());
            let bricks = d.bricks.filter(|_| !SDF_NO_BRICKS.load(std::sync::atomic::Ordering::Relaxed));
            let (glo, gdim) = match &bricks {
                Some(b) => ([b.lo.x, b.lo.y, b.lo.z, b.cell], [b.dims[0] as f32, b.dims[1] as f32, b.dims[2] as f32, b.n as f32]),
                None => ([0.0; 4], [0.0; 4]),
            };
            let u = ObjUniforms {
                m: m.to_cols_array_2d(),
                inv: m.inverse().to_cols_array_2d(),
                lo: [d.lo[0], d.lo[1], d.lo[2], smin],
                hi: [d.hi[0], d.hi[1], d.hi[2], 0.0],
                info: [d.slot as f32, d.slots.max(1) as f32, SDF_STEPS, 0.0],
                tiles: [0.0; 4],
                glo,
                gdim,
                rlo: [0.0; 4],
                rdim: [0.0; 4],
                roff: [0.0; 4],
            };
            let mut u = u;
            let buf = |label: &str, bytes: &[u8], usage: wgpu::BufferUsages| device.create_buffer_init(&wgpu::util::BufferInitDescriptor { label: Some(label), contents: bytes, usage });
            // a storage buffer may not be empty
            let pad = |v: &[[f32; 4]]| if v.is_empty() { vec![[0.0f32; 4]] } else { v.to_vec() };
            let code_buf = buf("sdf-code", bytemuck::cast_slice(&pad(&d.code)), wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST);
            let aux_buf = buf("sdf-aux", bytemuck::cast_slice(&pad(&d.aux)), wgpu::BufferUsages::STORAGE);
            let tile_buf = buf("sdf-tiles", bytemuck::cast_slice(&[[0.0f32; 4]]), wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_DST);
            let (cells_buf, bricks_buf) = match &bricks {
                Some(b) => (buf("sdf-cells", bytemuck::cast_slice(&b.cells), wgpu::BufferUsages::STORAGE), buf("sdf-bricks", bytemuck::cast_slice(&b.data), wgpu::BufferUsages::STORAGE)),
                None => (buf("sdf-cells", bytemuck::cast_slice(&[[0.0f32; 2]]), wgpu::BufferUsages::STORAGE), buf("sdf-bricks", bytemuck::cast_slice(&[0.0f32]), wgpu::BufferUsages::STORAGE)),
            };
            let tape = forme_core::tape::Tape::parse(&forme_core::Program { code: d.code.clone(), aux: d.aux.clone(), prim_count: 0 });
            // a big object: its regions, made once for this program
            let t_regions = std::time::Instant::now();
            let regions = tape.as_ref().filter(|t| t.bounds.len() >= SDF_REGIONS_FROM && !SDF_NO_REGIONS.load(std::sync::atomic::Ordering::Relaxed)).and_then(|t| {
                let (lo, hi) = (glam::Vec3::from(d.lo), glam::Vec3::from(d.hi));
                forme_core::tape::Regions::build(t, lo, hi, forme_core::tape::region_cells(t.bounds.len()))
            });
            let rdata_buf = match &regions {
                Some(r) => {
                    u.rlo = [r.lo.x, r.lo.y, r.lo.z, r.side];
                    u.rdim = [r.dims[0] as f32, r.dims[1] as f32, r.dims[2] as f32, r.margin];
                    u.roff = [r.links_at as f32, 0.0, 0.0, 0.0];
                    buf("sdf-regions", bytemuck::cast_slice(&r.words), wgpu::BufferUsages::STORAGE)
                }
                None => buf("sdf-regions", bytemuck::cast_slice(&[0u32]), wgpu::BufferUsages::STORAGE),
            };
            let rboxes = regions.as_ref().map(|r| r.boxes(SDF_REGION_BLOCK));
            if std::env::var("FORME_SDF_DEBUG").is_ok() {
                match &regions {
                    Some(r) => {
                        let (kept, most, total) = r.stats();
                        eprintln!("sdf upload: {} shapes, regions {:?} of {:.2} mm, {kept} with links, at most {most}, {total} in all, {} boxes, {:.1} ms", tape.as_ref().map(|t| t.bounds.len()).unwrap_or(0), r.dims, r.side, rboxes.as_ref().map(|b| b.len()).unwrap_or(0), t_regions.elapsed().as_secs_f64() * 1e3);
                    }
                    None => eprintln!("sdf upload: {} shapes, no regions", tape.as_ref().map(|t| t.bounds.len()).unwrap_or(0)),
                }
            }
            let ub = buf("sdf-object", bytemuck::bytes_of(&u), wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST);
            let bind = sdf_bind(device, &self.sdf_layout, [&ub, &code_buf, &aux_buf, &tile_buf, &cells_buf, &bricks_buf, &rdata_buf]);
            self.sdf_objs.push(SdfGpu { world: m, tape, code: d.code, u, ub, code_buf, aux_buf, tile_buf, cells_buf, bricks_buf, rdata_buf, bind, key: None, rboxes });
            for i in 0..8 {
                let c = glam::Vec3::new(if i & 1 == 0 { d.lo[0] } else { d.hi[0] }, if i & 2 == 0 { d.lo[1] } else { d.hi[1] }, if i & 4 == 0 { d.lo[2] } else { d.hi[2] });
                let w = m.transform_point3(c);
                for k in 0..3 {
                    lo[k] = lo[k].min(w[k]);
                    hi[k] = hi[k].max(w[k]);
                }
            }
        }
        self.sdf_bounds = (!self.sdf_objs.is_empty()).then_some((lo, hi));
    }

    /// Each SDF object's tiles for this view (made again when the view, the
    /// raymarch's resolution or the heat view change), its uniforms.
    fn update_sdf(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, view: &View, scale: u32) {
        use std::hash::{Hash, Hasher};
        let heat = SDF_HEAT.load(std::sync::atomic::Ordering::Relaxed);
        let tiled = !SDF_NO_TILES.load(std::sync::atomic::Ordering::Relaxed);
        let mut h = std::collections::hash_map::DefaultHasher::new();
        for v in [view.eye.x, view.eye.y, view.eye.z, view.target.x, view.target.y, view.target.z, view.fov_y, view.size[0], view.size[1], view.principal[0], view.principal[1]] {
            v.to_bits().hash(&mut h);
        }
        (scale, heat, tiled).hash(&mut h);
        let key = h.finish();
        for o in &mut self.sdf_objs {
            if o.key == Some(key) {
                continue;
            }
            o.key = Some(key);
            o.u.hi[3] = heat as u32 as f32;
            let mut rebind = false;
            if let Some(boxes) = &o.rboxes {
                // by regions: the tiles say only where the rays can meet it
                let (tiles, nx, ny) = sdf_tiles_boxes(boxes, o.world, view, SDF_TILE, 2.0 + 2.0 * scale as f32);
                o.u.tiles = [SDF_TILE, nx as f32, ny as f32, 0.0];
                rebind |= write_grow(device, queue, &mut o.tile_buf, "sdf-tiles", bytemuck::cast_slice(&tiles));
                queue.write_buffer(&o.ub, 0, bytemuck::bytes_of(&o.u));
                if rebind {
                    o.bind = sdf_bind(device, &self.sdf_layout, [&o.ub, &o.code_buf, &o.aux_buf, &o.tile_buf, &o.cells_buf, &o.bricks_buf, &o.rdata_buf]);
                }
                continue;
            }
            let tiles = o.tape.as_ref().filter(|_| tiled).map(|t| sdf_tiles(t, &o.code, o.world, view, SDF_TILE, 2.0 + 2.0 * scale as f32));
            match tiles {
                Some((extra, tiles, nx, ny)) => {
                    o.u.tiles = [SDF_TILE, nx as f32, ny as f32, 0.0];
                    let mut all = o.code.clone();
                    all.extend(extra);
                    rebind |= write_grow(device, queue, &mut o.code_buf, "sdf-code", bytemuck::cast_slice(&all));
                    rebind |= write_grow(device, queue, &mut o.tile_buf, "sdf-tiles", bytemuck::cast_slice(&tiles));
                }
                None => o.u.tiles = [0.0; 4],
            }
            queue.write_buffer(&o.ub, 0, bytemuck::bytes_of(&o.u));
            if rebind {
                o.bind = sdf_bind(device, &self.sdf_layout, [&o.ub, &o.code_buf, &o.aux_buf, &o.tile_buf, &o.cells_buf, &o.bricks_buf, &o.rdata_buf]);
            }
        }
    }

    /// Outlines drawn over the part (empty: none).
    /// The reference images to draw this frame: a picture is uploaded once
    /// (by its key), its place and opacity each time.
    pub fn upload_images(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, draws: &[ImageDraw]) {
        let srgb = self.format.is_srgb();
        for d in draws {
            if !self.img_tex.contains_key(&d.key) {
                let px = &d.pixels;
                let size = wgpu::Extent3d { width: px.w.max(1), height: px.h.max(1), depth_or_array_layers: 1 };
                // the picture's values are sRGB: read as such on an sRGB
                // target (linear in the shader, encoded again on the way out)
                let fmt = if srgb { wgpu::TextureFormat::Rgba8UnormSrgb } else { wgpu::TextureFormat::Rgba8Unorm };
                let tex = device.create_texture(&wgpu::TextureDescriptor { label: Some("image"), size, mip_level_count: 1, sample_count: 1, dimension: wgpu::TextureDimension::D2, format: fmt, usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST, view_formats: &[] });
                queue.write_texture(
                    wgpu::TexelCopyTextureInfo { texture: &tex, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },
                    &px.rgba,
                    wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(4 * size.width), rows_per_image: Some(size.height) },
                    size,
                );
                self.img_tex.insert(d.key, tex.create_view(&Default::default()));
            }
        }
        // the pictures no longer drawn are let go
        self.img_tex.retain(|k, _| draws.iter().any(|d| d.key == *k));
        // each picture's buffer and bind group kept while it is drawn
        let mut old: Vec<ImgGpu> = std::mem::take(&mut self.imgs);
        let mut out = Vec::with_capacity(draws.len());
        for d in draws {
            let c = d.corners;
            let u: [[f32; 4]; 5] = [[c[0][0], c[0][1], c[0][2], 1.0], [c[1][0], c[1][1], c[1][2], 1.0], [c[2][0], c[2][1], c[2][2], 1.0], [c[3][0], c[3][1], c[3][2], 1.0], [d.opacity, d.flip as u32 as f32, 0.0, 0.0]];
            let g = match old.iter().position(|g| g.key == d.key) {
                Some(k) => old.swap_remove(k),
                None => {
                    let ub = device.create_buffer(&wgpu::BufferDescriptor { label: Some("image-u"), size: std::mem::size_of::<[[f32; 4]; 5]>() as u64, usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST, mapped_at_creation: false });
                    let view = &self.img_tex[&d.key];
                    let bind = device.create_bind_group(&wgpu::BindGroupDescriptor {
                        label: Some("image-bg"),
                        layout: &self.img_layout,
                        entries: &[wgpu::BindGroupEntry { binding: 0, resource: ub.as_entire_binding() }, wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::TextureView(view) }, wgpu::BindGroupEntry { binding: 2, resource: wgpu::BindingResource::Sampler(&self.img_sampler) }],
                    });
                    ImgGpu { key: d.key, ub, bind, corners: c, over: d.over }
                }
            };
            queue.write_buffer(&g.ub, 0, bytemuck::cast_slice(&u));
            out.push(ImgGpu { corners: c, over: d.over, ..g });
        }
        self.imgs = out;
    }

    pub fn upload_overlay(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, lines: &[LineVertex]) {
        self.over_buf.upload(device, queue, bytemuck::cast_slice(lines), lines.len() as u32, "overlay");
        self.over_bounds = bounds_of(lines.iter().map(|v| &v.pos));
    }

    fn ensure_targets(&mut self, device: &wgpu::Device, size: [u32; 2]) {
        if self.targets.as_ref().map(|t| t.size == size).unwrap_or(false) {
            return;
        }
        let tex = |format: wgpu::TextureFormat, label: &str| {
            device
                .create_texture(&wgpu::TextureDescriptor {
                    label: Some(label),
                    size: wgpu::Extent3d { width: size[0], height: size[1], depth_or_array_layers: 1 },
                    mip_level_count: 1,
                    sample_count: MSAA,
                    dimension: wgpu::TextureDimension::D2,
                    format,
                    usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
                    view_formats: &[],
                })
                .create_view(&Default::default())
        };
        self.targets = Some(Targets { size, color: tex(self.format, "view-msaa"), depth: tex(DEPTH, "view-depth") });
    }

    /// The raymarch's targets at `size` (1 / scale of the view's).
    fn ensure_low(&mut self, device: &wgpu::Device, size: [u32; 2]) {
        if self.low.as_ref().map(|t| t.size == size).unwrap_or(false) {
            return;
        }
        let tex = |format: wgpu::TextureFormat, label: &str, sampled: bool| {
            device
                .create_texture(&wgpu::TextureDescriptor {
                    label: Some(label),
                    size: wgpu::Extent3d { width: size[0], height: size[1], depth_or_array_layers: 1 },
                    mip_level_count: 1,
                    sample_count: 1,
                    dimension: wgpu::TextureDimension::D2,
                    format,
                    usage: if sampled { wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::TEXTURE_BINDING } else { wgpu::TextureUsages::RENDER_ATTACHMENT },
                    view_formats: &[],
                })
                .create_view(&Default::default())
        };
        let color = tex(self.format, "sdf-low-color", true);
        let z = tex(wgpu::TextureFormat::R32Float, "sdf-low-z", true);
        let depth = tex(DEPTH, "sdf-low-depth", false);
        let bind = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("sdf-up-bg"),
            layout: &self.sdf_up_layout,
            entries: &[
                wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::TextureView(&color) },
                wgpu::BindGroupEntry { binding: 1, resource: wgpu::BindingResource::TextureView(&z) },
                wgpu::BindGroupEntry { binding: 2, resource: self.sdf_up_k.as_entire_binding() },
            ],
        });
        self.low = Some(LowTargets { size, color, z, depth, bind });
    }

    /// Draws the view and the UI into `target` (`size` pixels).
    pub fn render(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, target: &wgpu::TextureView, size: [u32; 2], f: Frame) {
        self.ensure_targets(device, size);
        let view = f.view;
        let (fwd, right, up) = view.basis();
        // depth range from what is drawn
        let mut zmin = f32::MAX;
        let mut zmax = f32::MIN;
        let refb = if f.reference == RefDraw::Hidden { None } else { self.ref_bounds };
        for (lo, hi) in [self.mesh_bounds, self.over_bounds, refb, self.sdf_bounds].into_iter().flatten() {
            for i in 0..8 {
                let c = glam::Vec3::new(if i & 1 == 0 { lo[0] } else { hi[0] }, if i & 2 == 0 { lo[1] } else { hi[1] }, if i & 4 == 0 { lo[2] } else { hi[2] });
                let z = (c - view.eye).dot(fwd);
                zmin = zmin.min(z);
                zmax = zmax.max(z);
            }
        }
        for g in &self.imgs {
            for c in g.corners {
                let z = (glam::Vec3::from(c) - view.eye).dot(fwd);
                zmin = zmin.min(z);
                zmax = zmax.max(z);
            }
        }
        if zmin > zmax {
            (zmin, zmax) = (1.0, 2.0);
        }
        let near = (zmin - 1.0).max(0.05);
        let far = (zmax + 1.0).max(near + 1.0);
        let l3 = |c: [f32; 3]| [lin(c[0]), lin(c[1]), lin(c[2])];
        let (s, sa) = (l3(f.sel.0), f.sel.1);
        let (h, ha) = (l3(f.hover.0), f.hover.1);
        let b = l3(f.base);
        let u = Uniforms {
            eye: [view.eye.x, view.eye.y, view.eye.z, (view.fov_y * 0.5).tan()],
            fwd: [fwd.x, fwd.y, fwd.z, 0.0],
            right: [right.x, right.y, right.z, 0.0],
            up: [up.x, up.y, up.z, 0.0],
            view: [view.size[0], view.size[1], view.principal[0], view.principal[1]],
            params: [near, far, LINE_PT * f.points_to_px, f.light as u32 as f32 + if f.studio { 2.0 } else { 0.0 }],
            sel: [s[0], s[1], s[2], sa],
            hover: [h[0], h[1], h[2], ha],
            base: [b[0], b[1], b[2], f.grid as u32 as f32],
            misc: match f.deviation {
                Some((range, tol)) => [f.origin as u32 as f32, 1.0, range, tol],
                None => [f.origin as u32 as f32, 0.0, 1.0, 0.0],
            },
            refc: {
                let c = l3(f.ref_color);
                [c[0], c[1], c[2], 0.22]
            },
        };
        queue.write_buffer(&self.uniforms, 0, bytemuck::bytes_of(&u));
        for (id, deltas) in &f.textures.set {
            for delta in deltas.iter() {
                self.egui.update_texture(device, queue, *id, delta);
            }
        }
        let mut enc = device.create_command_encoder(&wgpu::CommandEncoderDescriptor { label: Some("frame") });
        let sd = egui_wgpu::ScreenDescriptor { size_in_pixels: size, pixels_per_point: f.points_to_px };
        let extra = self.egui.update_buffers(device, queue, &mut enc, f.paint, &sd);
        // the SDF objects at a lower resolution first (1:2, 1:4), into
        // their own colour and depth, scaled up in the view's pass
        let scale = f.sdf_scale.max(1);
        self.update_sdf(device, queue, &view, scale);
        let low = scale > 1 && !self.sdf_objs.is_empty();
        if low {
            let ls = [size[0].div_ceil(scale).max(1), size[1].div_ceil(scale).max(1)];
            self.ensure_low(device, ls);
            queue.write_buffer(&self.sdf_up_k, 0, bytemuck::cast_slice(&[ls[0] as f32 / size[0] as f32, ls[1] as f32 / size[1] as f32, 0.0, 0.0]));
            let t = self.low.as_ref().unwrap();
            let mut pass = enc.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("sdf-low"),
                color_attachments: &[
                    Some(wgpu::RenderPassColorAttachment { view: &t.color, depth_slice: None, resolve_target: None, ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::TRANSPARENT), store: wgpu::StoreOp::Store } }),
                    Some(wgpu::RenderPassColorAttachment { view: &t.z, depth_slice: None, resolve_target: None, ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color { r: 1.0, g: 0.0, b: 0.0, a: 1.0 }), store: wgpu::StoreOp::Store } }),
                ],
                depth_stencil_attachment: Some(wgpu::RenderPassDepthStencilAttachment { view: &t.depth, depth_ops: Some(wgpu::Operations { load: wgpu::LoadOp::Clear(1.0), store: wgpu::StoreOp::Discard }), stencil_ops: None }),
                ..Default::default()
            });
            pass.set_bind_group(0, &self.bind, &[]);
            pass.set_pipeline(&self.sdf_low);
            for o in &self.sdf_objs {
                pass.set_bind_group(1, &o.bind, &[]);
                pass.draw(0..36, 0..1);
            }
        }
        {
            let t = self.targets.as_ref().unwrap();
            let mut pass = enc.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("view"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &t.color,
                    depth_slice: None,
                    resolve_target: Some(target),
                    ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::BLACK), store: wgpu::StoreOp::Discard },
                })],
                depth_stencil_attachment: Some(wgpu::RenderPassDepthStencilAttachment { view: &t.depth, depth_ops: Some(wgpu::Operations { load: wgpu::LoadOp::Clear(1.0), store: wgpu::StoreOp::Discard }), stencil_ops: None }),
                ..Default::default()
            });
            pass.set_bind_group(0, &self.bind, &[]);
            pass.set_pipeline(&self.bg);
            pass.draw(0..3, 0..1);
            let refm = match (&self.ref_buf.buf, self.ref_buf.count) {
                (Some(buf), n) if n > 0 => Some((buf, n)),
                _ => None,
            };
            if let (Some((buf, n)), RefDraw::Solid) = (refm, f.reference) {
                pass.set_pipeline(&self.ref_solid);
                pass.set_vertex_buffer(0, buf.slice(..));
                pass.draw(0..n, 0..1);
            }
            if let (Some(buf), n) = (&self.mesh_buf.buf, self.mesh_buf.count) {
                if n > 0 && f.xray {
                    pass.set_vertex_buffer(0, buf.slice(..));
                    pass.set_pipeline(&self.xray_depth);
                    pass.draw(0..n, 0..1);
                    pass.set_pipeline(&self.xray);
                    pass.draw(0..n, 0..1);
                } else if n > 0 {
                    pass.set_pipeline(&self.mesh);
                    pass.set_vertex_buffer(0, buf.slice(..));
                    pass.draw(0..n, 0..1);
                }
            }
            // the SDF objects, raymarched into the same depth (opaque first)
            if low {
                pass.set_pipeline(&self.sdf_up);
                pass.set_bind_group(0, &self.low.as_ref().unwrap().bind, &[]);
                pass.draw(0..3, 0..1);
                pass.set_bind_group(0, &self.bind, &[]);
            } else if !self.sdf_objs.is_empty() {
                pass.set_pipeline(&self.sdf);
                for o in &self.sdf_objs {
                    pass.set_bind_group(1, &o.bind, &[]);
                    pass.draw(0..36, 0..1);
                }
            }
            // reference images behind the part: hidden where it is in front
            if self.imgs.iter().any(|g| !g.over) {
                pass.set_pipeline(&self.img_back);
                for g in self.imgs.iter().filter(|g| !g.over) {
                    pass.set_bind_group(1, &g.bind, &[]);
                    pass.draw(0..6, 0..1);
                }
            }
            // reference images over the part (the edges still over them)
            if self.imgs.iter().any(|g| g.over) {
                pass.set_pipeline(&self.img_over);
                for g in self.imgs.iter().filter(|g| g.over) {
                    pass.set_bind_group(1, &g.bind, &[]);
                    pass.draw(0..6, 0..1);
                }
            }
            // then what is see-through: the meshes' glass, the SDF objects'
            if let (Some(buf), n) = (&self.mesh_buf.buf, self.mesh_buf.count) {
                if n > 0 && !f.xray && self.glass {
                    pass.set_vertex_buffer(0, buf.slice(..));
                    pass.set_pipeline(&self.glass_back);
                    pass.draw(0..n, 0..1);
                    pass.set_pipeline(&self.glass_front);
                    pass.draw(0..n, 0..1);
                }
            }
            if let (Some(buf), n) = (&self.edge_buf.buf, self.edge_buf.count) {
                if n > 0 {
                    pass.set_pipeline(&self.lines);
                    pass.set_vertex_buffer(0, buf.slice(..));
                    pass.draw(0..n, 0..1);
                }
            }
            if let (Some(buf), n) = (&self.over_buf.buf, self.over_buf.count) {
                if n > 0 {
                    pass.set_vertex_buffer(0, buf.slice(..));
                    pass.set_pipeline(&self.over_hidden);
                    pass.draw(0..n, 0..1);
                    pass.set_pipeline(&self.over_visible);
                    pass.draw(0..n, 0..1);
                }
            }
            // seen through: its nearest layer only (its depth first), over
            // the part and the outlines
            if let (Some((buf, n)), RefDraw::Ghost) = (refm, f.reference) {
                pass.set_vertex_buffer(0, buf.slice(..));
                pass.set_pipeline(&self.ref_depth);
                pass.draw(0..n, 0..1);
                pass.set_pipeline(&self.ref_ghost);
                pass.draw(0..n, 0..1);
            }
        }
        {
            let mut pass = enc
                .begin_render_pass(&wgpu::RenderPassDescriptor {
                    label: Some("ui"),
                    color_attachments: &[Some(wgpu::RenderPassColorAttachment { view: target, depth_slice: None, resolve_target: None, ops: wgpu::Operations { load: wgpu::LoadOp::Load, store: wgpu::StoreOp::Store } })],
                    ..Default::default()
                })
                .forget_lifetime();
            self.egui.render(&mut pass, f.paint, &sd);
        }
        queue.submit(extra.into_iter().chain(std::iter::once(enc.finish())));
        for id in &f.textures.free {
            self.egui.free_texture(id);
        }
        f.textures.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use glam::{Mat4, Quat, Vec3};

    /// A plate with holes, bosses and rivets round it (as the bench's).
    fn plate() -> forme_core::Scene {
        use forme_core::{CombineMode, NodeSpec, PrimKind, Shape};
        let sh = |k: PrimKind, s: Vec3| {
            let mut x = Shape::new(k);
            x.size = s;
            x
        };
        let mut s = forme_core::Scene::new();
        let root = s.root;
        s.add(root, NodeSpec::shape("Plate", sh(PrimKind::Box, Vec3::new(40.0, 3.0, 25.0))));
        for i in 0..4 {
            let x = -30.0 + i as f32 * 20.0;
            s.add(root, NodeSpec::shape("Hole", sh(PrimKind::Cylinder, Vec3::new(3.0, 6.0, 0.0))).at(Vec3::new(x, 0.0, -12.0)).mode(CombineMode::Carve).blend(0.8));
            s.add(root, NodeSpec::shape("Boss", sh(PrimKind::Cylinder, Vec3::new(4.0, 5.0, 0.0))).at(Vec3::new(x, 6.0, 10.0)).blend(1.5));
        }
        for i in 0..10 {
            let a = i as f32 / 10.0 * std::f32::consts::TAU;
            s.add(root, NodeSpec::shape("Rivet", sh(PrimKind::Sphere, Vec3::splat(1.5))).at(Vec3::new(a.cos() * 38.0, 4.0, a.sin() * 22.0)).blend(0.5));
        }
        s
    }

    /// Each tile's program gives the whole program's surface on the stretch
    /// of its rays it keeps (the same value, or the same side by more than
    /// half a mm), and off that stretch, or in a tile left empty, the rays
    /// meet nothing.
    #[test]
    fn tiles_run_what_their_rays_meet() {
        for (name, scene) in [("plate", plate()), ("grenade", forme_core::demo::grenade())] {
            let prog = forme_core::compile(&scene);
            let tape = forme_core::tape::Tape::parse(&prog).expect("a program read as an expression");
            let world = Mat4::from_scale_rotation_translation(Vec3::splat(1.3), Quat::from_rotation_y(0.4), Vec3::new(5.0, 0.0, -3.0));
            let (lo, hi) = scene.bounds();
            let c = world.transform_point3((lo + hi) * 0.5);
            let r = world.transform_vector3(hi - lo).length();
            let view = View { eye: c + Vec3::new(0.5, 0.35, 1.0).normalize() * r * 1.1, target: c, fov_y: 0.7, size: [640.0, 400.0], principal: [320.0, 200.0] };
            let (extra, tiles, nx, ny) = sdf_tiles(&tape, &prog.code, world, &view, 32.0, 2.0);
            assert_eq!(tiles.len() as u32, nx * ny);
            let mut code = prog.code.clone();
            code.extend(extra);
            let inv = world.inverse();
            let (mut checked, mut empty, mut kinds) = (0, 0, std::collections::HashSet::new());
            for py in (0..400).step_by(5) {
                for px in (0..640).step_by(5) {
                    let tile = tiles[(py / 32 * nx + px / 32) as usize];
                    kinds.insert(tile[0] as i64);
                    let small = (tile[0] >= 0.0).then(|| forme_core::Program { code: code[tile[0] as usize..].to_vec(), aux: prog.aux.clone(), prim_count: prog.prim_count });
                    let (o, d) = view.ray(px as f32 + 0.5, py as f32 + 0.5);
                    let (ro, rd) = (inv.transform_point3(o), inv.transform_vector3(d));
                    for k in 0..300 {
                        let t = k as f32 * r * 2.4 / 300.0;
                        let p = ro + rd * t;
                        let full = prog.eval(p).0;
                        match &small {
                            Some(s) if t >= tile[1] && t <= tile[2] => {
                                let v = s.eval(p).0;
                                assert!((v - full).abs() < 1e-3 || (v.signum() == full.signum() && v.abs() > 0.5 && full.abs() > 0.5), "{name}: pixel {px},{py} t {t}: tile {v}, whole {full}");
                                checked += 1;
                            }
                            _ => {
                                assert!(full > 0.0, "{name}: pixel {px},{py} t {t} ({tile:?}): the whole program is inside ({full}) where the tile meets nothing");
                                empty += 1;
                            }
                        }
                    }
                }
            }
            eprintln!("{name}: {} tiles, {} programs, {checked} points compared, {empty} off the tiles' stretches", tiles.len(), kinds.len());
            assert!(kinds.len() > 3, "{name}: the tiles run {} programs", kinds.len());
        }
    }

    /// The tiles of a tank of n shapes on a 3200 × 1800 view (ignored;
    /// prints): the time to make them, the programs, the rows uploaded, the
    /// longest program a tile runs. `FORME_STRESS_N` = sizes.
    #[test]
    #[ignore]
    fn tiles_stress_probe() {
        let sizes: Vec<usize> = std::env::var("FORME_STRESS_N").ok().map(|s| s.split(',').filter_map(|v| v.trim().parse().ok()).collect()).unwrap_or_else(|| vec![100, 500, 1000, 2000, 4000, 8000]);
        for n in sizes {
            let scene = forme_core::demo::tank(n);
            let prog = forme_core::compile(&scene);
            let t = std::time::Instant::now();
            let tape = forme_core::tape::Tape::parse(&prog).expect("a program read as an expression");
            let t_parse = t.elapsed().as_secs_f64() * 1e3;
            let (lo, hi) = scene.bounds();
            let c = (lo + hi) * 0.5;
            let r = (hi - lo).length();
            for (name, dist) in [("whole", 1.0f32), ("close", 0.35)] {
                let view = View { eye: c + Vec3::new(0.8, 0.5, 1.0).normalize() * r * dist, target: c, fov_y: 0.7, size: [3200.0, 1800.0], principal: [1600.0, 900.0] };
                let t = std::time::Instant::now();
                let (extra, tiles, nx, ny) = sdf_tiles(&tape, &prog.code, Mat4::IDENTITY, &view, 32.0, 4.0);
                let ms = t.elapsed().as_secs_f64() * 1e3;
                let mut starts: Vec<i64> = tiles.iter().map(|t| t[0] as i64).collect();
                starts.sort();
                starts.dedup();
                let whole = tiles.iter().filter(|t| t[0] == 0.0).count();
                let mut code = prog.code.clone();
                code.extend(&extra);
                // the longest program a tile runs, in instructions
                let longest = tiles.iter().filter(|t| t[0] >= 0.0).map(|t| {
                    let s = t[0] as usize;
                    let mut e = s;
                    while e < code.len() && code[e][0] as u32 != forme_core::program::OP_END {
                        e += 4;
                    }
                    (e - s) / 4
                }).max().unwrap_or(0);
                println!("{n:>5} {name:>5}: tape {t_parse:.1} ms, tiles {ms:>6.1} ms, {}x{} tiles, {} programs, {} tiles run the whole, {} rows uploaded ({:.1} MB), longest tile program {longest} instr (whole {})", nx, ny, starts.len(), whole, code.len(), code.len() as f64 * 16.0 / 1e6, prog.code.len() / 4);
            }
        }
    }
}
