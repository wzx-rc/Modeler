
// ------------------------------------------------------------------ SDF
// SDF objects raymarched (Romain, 7 Dec.: the old Forme SDF's raymarcher,
// `crates/forme-render/src/sdf.wgsl` on `claude/nurbs`). The interpreter
// below is that file's, unchanged: it must stay identical to
// `forme_core::program` (`Program::eval`, `eval_prim`, `combine`, `zone_k`).
// Each object is drawn as its scene's box; the fragment marches the ray in
// the scene's own space and writes the depth of the surface it finds, so
// the object sits in the depth buffer as its mesh would.

struct ObjU {
    m: mat4x4<f32>,      // scene -> world (the feature's frame, its stretch)
    inv: mat4x4<f32>,    // world -> scene
    lo: vec4<f32>,       // scene box min, w = the frame's smallest scale
    hi: vec4<f32>,       // scene box max, w = 1: the count of field evaluations drawn (harness)
    info: vec4<f32>,     // x = first face slot, y = slot count, z = max field evaluations a ray
    tiles: vec4<f32>,    // x = a tile's side (view px; 0: no tiles), y = tiles across, z = down
    glo: vec4<f32>,      // the grid of bricks: its corner, w = a cell's side (0: no grid)
    gdim: vec4<f32>,     // its cells along x, y, z, w = samples along a brick's edge
    rlo: vec4<f32>,      // the regions (`forme_core::tape::Regions`): their corner, w = a region's side
    rdim: vec4<f32>,     // regions along x, y, z (x 0: none, the tile's program), w = the margin
    roff: vec4<f32>,     // x = where the links' [start, end] rows begin in `rdata`; y = 0 always (`once`)
};
@group(1) @binding(0) var<uniform> o: ObjU;
@group(1) @binding(1) var<storage, read> code: array<vec4<f32>>;
@group(1) @binding(2) var<storage, read> aux: array<vec4<f32>>;
// per tile of the view: where its program starts in `code` (−1: nothing
// meets it), the stretch of the rays it can meet anything in (world mm)
@group(1) @binding(3) var<storage, read> tiles: array<vec4<f32>>;
// the grid: per cell its centre's value and its brick (−1: none); the bricks
@group(1) @binding(4) var<storage, read> cells: array<vec2<f32>>;
@group(1) @binding(5) var<storage, read> bricks: array<f32>;
// the regions: per region [first, count] (count 0: the bits of a lower
// bound of the field there), the lists of links, the links' [start, end]
@group(1) @binding(6) var<storage, read> rdata: array<u32>;

// the program this pixel runs (its tile's), the field evaluations made
var<private> tape: u32;
var<private> evals: u32;

const OP_END: u32 = 0u;
const OP_EMPTY: u32 = 1u;
const OP_RESET: u32 = 2u;
const OP_AFFINE: u32 = 3u;
const OP_RADIAL: u32 = 4u;
const OP_LINEAR: u32 = 5u;
const OP_MIRROR: u32 = 6u;
const OP_PRIM: u32 = 7u;
const OP_COMBINE: u32 = 8u;
const OP_BOUND: u32 = 9u;
const EMPTY_DIST: f32 = 100000.0;
const SQRT1_2: f32 = 0.70710678;
const PI: f32 = 3.14159265;
const TAU: f32 = 6.28318531;

fn extrude(d2: f32, h: f32) -> f32 {
    let w = vec2<f32>(d2, h);
    return min(max(w.x, w.y), 0.0) + length(max(w, vec2<f32>(0.0)));
}

fn seg_d2(p: vec2<f32>, a: vec2<f32>, b: vec2<f32>) -> f32 {
    let e = b - a;
    let w = p - a;
    let q = w - e * clamp(dot(w, e) / max(dot(e, e), 1e-12), 0.0, 1.0);
    return dot(q, q);
}

fn cross2(a: vec2<f32>, b: vec2<f32>) -> f32 {
    return a.x * b.y - a.y * b.x;
}

// the minor arc from a to b round c (program.rs arc_dist)
fn arc_dist(p: vec2<f32>, a: vec2<f32>, b: vec2<f32>, c: vec2<f32>) -> f32 {
    let u = a - c;
    let v = b - c;
    let w = p - c;
    var sg = 1.0;
    if (cross2(u, v) < 0.0) {
        sg = -1.0;
    }
    if (cross2(u, w) * sg >= 0.0 && cross2(w, v) * sg >= 0.0) {
        return abs(length(w) - length(u));
    }
    return min(length(p - a), length(p - b));
}

// the quadratic Bezier a (control c) b (program.rs quad_dist)
fn quad_dist(p: vec2<f32>, a: vec2<f32>, b: vec2<f32>, c: vec2<f32>) -> f32 {
    let k1 = (c - a) * 2.0;
    let k2 = a - c * 2.0 + b;
    var best = 1e30;
    var t = 0.0;
    for (var i = 0u; i < 5u; i = i + 1u) {
        let s = f32(i) * 0.25;
        let q = a + (k1 + k2 * s) * s - p;
        let d = dot(q, q);
        if (d < best) {
            best = d;
            t = s;
        }
    }
    for (var i = 0u; i < 4u; i = i + 1u) {
        let q = a + (k1 + k2 * t) * t - p;
        let dp = k1 + k2 * (2.0 * t);
        let g = dot(q, dp);
        let h = dot(dp, dp) + dot(q, k2 * 2.0);
        t = clamp(t - g / max(h, 1e-9 + 0.1 * dot(dp, dp)), 0.0, 1.0);
    }
    let q = a + (k1 + k2 * t) * t - p;
    return sqrt(min(best, dot(q, q)));
}

fn in_sliver(kind: u32, p: vec2<f32>, a: vec2<f32>, b: vec2<f32>, c: vec2<f32>) -> bool {
    if (kind == 1u) {
        let e = b - a;
        let w = p - a;
        return dot(p - c, p - c) < dot(a - c, a - c) && ((cross2(e, w) > 0.0) != (cross2(e, c - a) > 0.0));
    }
    let e1 = c - a;
    let e2 = b - a;
    let w = p - a;
    let det = cross2(e1, e2);
    if (abs(det) < 1e-12) {
        return false;
    }
    let s = cross2(w, e2) / det;
    let t = cross2(e1, w) / det;
    let u = 0.5 * s + t;
    return s > 0.0 && u * u - t < 0.0;
}

// a profile's pieces (program.rs sd_profile): rows [a, c] from off, their
// kinds packed four a row after them
fn sd_profile(off: u32, count: u32, p: vec2<f32>) -> f32 {
    var d2 = 1e30;
    var s = 1.0;
    for (var i = 0u; i < count; i = i + 1u) {
        let r = aux[off + i];
        let rn = aux[off + (i + 1u) % count];
        let a = r.xy;
        let c = r.zw;
        let b = rn.xy;
        let e = b - a;
        let w = p - a;
        let c1 = p.y >= a.y;
        let c2 = p.y < b.y;
        let c3 = e.x * w.y > e.y * w.x;
        if ((c1 && c2 && c3) || (!c1 && !c2 && !c3)) {
            s = -s;
        }
        let kv = aux[off + count + i / 4u];
        let k = u32(kv[i % 4u]);
        if (k == 0u) {
            d2 = min(d2, seg_d2(p, a, b));
        } else {
            var d = 0.0;
            if (k == 1u) {
                d = arc_dist(p, a, b, c);
            } else {
                d = quad_dist(p, a, b, c);
            }
            d2 = min(d2, d * d);
            if (in_sliver(k, p, a, b, c)) {
                s = -s;
            }
        }
    }
    return s * sqrt(d2);
}

fn sd_regular_polygon(p: vec2<f32>, r: f32, n: f32) -> f32 {
    let an = PI / n;
    let a = atan2(p.x, p.y);
    let m = 2.0 * an;
    let bn = (a - m * floor(a / m)) - an;
    let l = length(p);
    var q = vec2<f32>(l * cos(bn), l * abs(sin(bn)));
    q = q - r * vec2<f32>(cos(an), sin(an));
    q.y = q.y + clamp(-q.y, 0.0, r * sin(an));
    return length(q) * sign(q.x);
}

fn min3(v: vec3<f32>) -> f32 {
    return min(v.x, min(v.y, v.z));
}

// Per-edge fillets (radius > 0) or chamfers (< 0), stored in aux.
fn edge_r(off: u32, i: u32) -> f32 {
    let v = aux[off / 2u + i / 4u];
    return v[i % 4u];
}

fn wedge(qb: f32, qc: f32, r: f32, cap: f32) -> f32 {
    if (r < 0.0) {
        return max(max(qb, qc), (qb + qc - r) * SQRT1_2);
    }
    let rr = min(r, cap);
    let v = vec2<f32>(qb + rr, qc + rr);
    return length(max(v, vec2<f32>(0.0))) + min(max(v.x, v.y), 0.0) - rr;
}

fn oct_k(sb: f32, sc: f32) -> u32 {
    if (sb >= 0.0) {
        if (sc >= 0.0) { return 0u; }
        return 3u;
    }
    if (sc >= 0.0) { return 1u; }
    return 2u;
}

fn box_edges(p: vec3<f32>, size: vec3<f32>, off: u32) -> f32 {
    let q = abs(p) - size;
    let r0 = edge_r(off, oct_k(p.y, p.z));
    let r1 = edge_r(off, 4u + oct_k(p.z, p.x));
    let r2 = edge_r(off, 8u + oct_k(p.x, p.y));
    var d = max(wedge(q.y, q.z, r0, min(size.y, size.z)), max(wedge(q.z, q.x, r1, min(size.z, size.x)), wedge(q.x, q.y, r2, min(size.x, size.y))));
    let rm = min(min(r0, r1), min(r2, min3(size)));
    if (rm > 0.0) {
        let qs = q + vec3<f32>(rm);
        d = max(d, length(max(qs, vec3<f32>(0.0))) + min(max(qs.x, max(qs.y, qs.z)), 0.0) - rm);
    }
    return d;
}

// a Cube's cage (forme_core::cage::hexa): its 12 radii, then its 6
// planes in the aux buffer
fn hexa_wedge(qb: f32, qc: f32, r: f32) -> f32 {
    if (r < 0.0) {
        return max(max(qb, qc), (qb + qc - r) * SQRT1_2);
    }
    if (r == 0.0) {
        return max(qb, qc);
    }
    let v = vec2<f32>(qb + r, qc + r);
    return length(max(v, vec2<f32>(0.0))) + min(max(v.x, v.y), 0.0) - r;
}

fn hexa(p: vec3<f32>, off: u32) -> f32 {
    let k = off / 2u + 3u;
    var q = vec3<f32>(0.0);
    var s = vec3<f32>(1.0);
    for (var a = 0u; a < 3u; a = a + 1u) {
        let pu = aux[k + 2u * a];
        let pw = aux[k + 2u * a + 1u];
        let u = dot(pu.xyz, p) - pu.w;
        let w = dot(pw.xyz, p) - pw.w;
        q[a] = max(u, w);
        if (u >= w) { s[a] = 1.0; } else { s[a] = -1.0; }
    }
    let r0 = edge_r(off, oct_k(s.y, s.z));
    let r1 = edge_r(off, 4u + oct_k(s.z, s.x));
    let r2 = edge_r(off, 8u + oct_k(s.x, s.y));
    var d = max(hexa_wedge(q.y, q.z, r0), max(hexa_wedge(q.z, q.x, r1), hexa_wedge(q.x, q.y, r2)));
    let rm = min(r0, min(r1, r2));
    if (rm > 0.0) {
        let qs = q + vec3<f32>(rm);
        d = max(d, length(max(qs, vec3<f32>(0.0))) + min(max(qs.x, max(qs.y, qs.z)), 0.0) - rm);
    }
    return d;
}

fn cyl_edges(p: vec3<f32>, size: vec3<f32>, r: f32) -> f32 {
    let dx = length(p.xz) - size.x;
    let dy = abs(p.y) - size.y;
    if (r < 0.0) {
        return max(extrude(dx, dy), (dx + dy - r) * SQRT1_2);
    }
    let rr = min(r, min(size.x, size.y));
    return extrude(dx + rr, dy + rr) - rr;
}

fn eval_prim(pc: u32, p_in: vec3<f32>) -> f32 {
    let w0 = code[pc];
    let w1 = code[pc + 1u];
    let w2 = code[pc + 2u];
    let w3 = code[pc + 3u];
    let kind = u32(w0.y);
    let size = w1.xyz;
    let rnd = max(w1.w, 0.0);
    let chamfer = max(w2.x, 0.0);
    let taper = w2.y;
    let shell = w2.z;
    let sides = w2.w;
    var p = p_in;
    var lip = 1.0;
    if (abs(taper) > 1e-4 && kind != 8u && kind != 9u) {
        let hy = max(size.y, 1e-3);
        let t = clamp(p.y / (2.0 * hy) + 0.5, 0.0, 1.0);
        let f = max(1.0 - taper * t, 0.05);
        p.x = p.x / f;
        p.z = p.z / f;
        lip = min(f, 1.0) * 0.85;
    }
    var d = EMPTY_DIST;
    let per_edge = w3.w > 0.5;
    let eoff = u32(w3.x);
    switch kind {
        case 0u: {
          if (w3.w > 1.5) {
            d = hexa(p, eoff);
          } else if (per_edge) {
            d = box_edges(p, size, eoff);
          } else {
            let r = min(rnd, min3(size));
            let q = abs(p) - (size - vec3<f32>(r));
            d = length(max(q, vec3<f32>(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0) - r;
            if (chamfer > 0.0) {
                let q2 = abs(p) - size;
                d = max(d, (q2.x + q2.y + chamfer) * SQRT1_2);
                d = max(d, (q2.x + q2.z + chamfer) * SQRT1_2);
                d = max(d, (q2.y + q2.z + chamfer) * SQRT1_2);
            }
          }
        }
        case 1u: {
          if (per_edge) {
            var r = edge_r(eoff, 1u);
            if (p.y >= 0.0) { r = edge_r(eoff, 0u); }
            d = cyl_edges(p, size, r);
          } else {
            let r = min(rnd, min(size.x, size.y));
            let dx = length(p.xz) - size.x;
            let dy = abs(p.y) - size.y;
            d = extrude(dx + r, dy + r) - r;
            if (chamfer > 0.0) {
                d = max(d, (dx + dy + chamfer) * SQRT1_2);
            }
          }
        }
        case 2u: {
            let r = max(size, vec3<f32>(1e-3));
            let k0 = length(p / r);
            let k1 = length(p / (r * r));
            if (k1 < 1e-6) {
                d = -min3(r);
            } else {
                d = k0 * (k0 - 1.0) / k1;
            }
        }
        case 3u: {
            var q = p;
            q.y = q.y - clamp(q.y, -size.y, size.y);
            d = length(q) - size.x;
        }
        case 4u: {
            let q = vec2<f32>(length(p.xz) - size.x, p.y);
            d = length(q) - size.z;
        }
        case 5u: {
            let r = min(rnd, size.y);
            let h = size.y - r;
            let r1 = max(size.x - r, 0.0);
            let r2 = max(size.z - r, 0.0);
            let q = vec2<f32>(length(p.xz), p.y);
            let k1 = vec2<f32>(r2, h);
            let k2 = vec2<f32>(r2 - r1, 2.0 * h);
            var rr = r2;
            if (q.y < 0.0) {
                rr = r1;
            }
            let ca = vec2<f32>(q.x - min(q.x, rr), abs(q.y) - h);
            let cb = q - k1 + k2 * clamp(dot(k1 - q, k2) / max(dot(k2, k2), 1e-9), 0.0, 1.0);
            var s = 1.0;
            if (cb.x < 0.0 && ca.y < 0.0) {
                s = -1.0;
            }
            d = s * sqrt(min(dot(ca, ca), dot(cb, cb))) - r;
        }
        case 6u: {
            let r = min(rnd, size.y);
            let d2 = sd_regular_polygon(p.xz, size.x - r, max(sides, 3.0));
            d = extrude(d2, abs(p.y) - size.y + r) - r;
        }
        case 7u: {
            let r = rnd;
            let mid = (size.x + size.z) * 0.5;
            let hw = max((size.x - size.z) * 0.5, 1e-3);
            let d2 = abs(length(p.xz) - mid) - hw;
            d = extrude(d2 + r, abs(p.y) - size.y + r) - r;
        }
        case 8u: {
            let off = u32(w3.x);
            let count = u32(w3.y);
            if (count >= 3u) {
                if (w3.z > 0.5) {
                    let q = vec2<f32>(length(p.xz), p.y);
                    d = sd_profile(off, count, q) - rnd;
                } else {
                    let d2 = sd_profile(off, count, p.xy);
                    d = extrude(d2 + rnd, abs(p.z) - size.z + rnd) - rnd;
                }
            }
        }
        case 9u: {
            // a Polyhedron: the largest of its planes' distances
            let off = u32(w3.x);
            let count = u32(w3.y);
            if (count >= 4u) {
                var m = -1e30;
                for (var i = 0u; i < count; i = i + 1u) {
                    let q = aux[off + i];
                    m = max(m, dot(q.xyz, p) - q.w);
                }
                d = m - rnd;
            }
        }
        default: {}
    }
    if (shell > 0.0) {
        // shell: hollow, a wall `shell` thick inside the outer surface
        let h = shell * 0.5;
        d = abs(d + h) - h;
    }
    return d * lip;
}

// Blend size near local junction fillets (BlendZone::k_at in scene.rs,
// zone_k in program.rs, bake/field.rs): full along each stored curve piece,
// fading to the combine's own blend away from it.
fn zone_k(base: f32, start: u32, count: u32, pw: vec3<f32>) -> f32 {
    var k = base;
    var row = start;
    for (var z = 0u; z < count; z = z + 1u) {
        let h = aux[row];
        let np = u32(h.y);
        var d = 1e30;
        if (np == 1u) {
            d = length(pw - aux[row + 1u].xyz);
        }
        for (var i = 0u; i + 1u < np; i = i + 1u) {
            let a = aux[row + 1u + i].xyz;
            let b = aux[row + 2u + i].xyz;
            let ab = b - a;
            let t = clamp(dot(pw - a, ab) / max(dot(ab, ab), 1e-9), 0.0, 1.0);
            d = min(d, length(pw - (a + ab * t)));
        }
        let r = h.x;
        let reach = r * 1.5 + 0.5;
        let fade = max(r * 2.0, 3.0);
        let s = clamp((d - reach) / fade, 0.0, 1.0);
        k = max(k, r * (1.0 - s * s * (3.0 - 2.0 * s)));
        row = row + 1u + np;
    }
    return k;
}
fn combine(a: vec2<f32>, b: vec2<f32>, w0: vec4<f32>, w1: vec4<f32>) -> vec2<f32> {
    let mode = u32(w0.y);
    let k = w0.z;
    let chamfer = w0.w > 0.5;
    let depth = w1.x;
    let width = w1.y;
    let da = a.x;
    let db = b.x;
    if (mode == 0u) {
        var m = a.y;
        if (db < da) {
            m = b.y;
        }
        var d = min(da, db);
        if (k > 0.0) {
            if (chamfer) {
                d = min(d, (da + db - k) * SQRT1_2);
            } else {
                let h = max(k - abs(da - db), 0.0) / k;
                d = d - h * h * k * 0.25;
            }
        }
        return vec2<f32>(d, m);
    }
    if (mode == 1u || mode == 2u) {
        var nb = db;
        if (mode == 1u) {
            nb = -db;
        }
        var m = a.y;
        if (nb > da) {
            m = b.y;
        }
        var d = max(da, nb);
        if (k > 0.0) {
            if (chamfer) {
                d = max(d, (da + nb + k) * SQRT1_2);
            } else {
                let h = max(k - abs(da - nb), 0.0) / k;
                d = d + h * h * k * 0.25;
            }
        }
        return vec2<f32>(d, m);
    }
    if (mode == 3u) {
        return vec2<f32>(max(da, min(da + depth, width - abs(db))), a.y);
    }
    if (mode == 4u) {
        let t = max(da - depth, abs(db) - width);
        var m = a.y;
        if (t < da) {
            m = b.y;
        }
        return vec2<f32>(min(da, t), m);
    }
    return a;
}

// A loop bound the shader compiler cannot see through (`roff.y` is always
// 0): the loops over the samples and the normal's points stay loops, so the
// interpreter they call is compiled once there, not once per turn (each copy
// is the whole program interpreter: with 18 of them the raymarch ran 1.7 to
// 2 times slower on Romain's GPU)
fn once(n: u32) -> u32 {
    return n + u32(o.roff.y);
}

// the interpreter: from `start` to the program's END, or (count > 0) the
// `count` links listed in `rdata` from `first`, one after the other on one
// stack begun with the empty set (`Program::eval_links`), the result the
// stack's top
fn exec(start: u32, first: u32, count: u32, pw: vec3<f32>) -> vec2<f32> {
    var stack: array<vec2<f32>, 16>;
    var sp = 0u;
    var p = pw;
    var sc = 1.0;
    var pc = start;
    evals = evals + 1u;
    let n = arrayLength(&code);
    var end = n;
    var li = 0u;
    if (count > 0u) {
        stack[0] = vec2<f32>(EMPTY_DIST, 0.0);
        sp = 1u;
        end = 0u;
    }
    // pc only moves on: at most one turn per instruction of the buffer and
    // one per link (a fixed cap of 4096 left the shapes past about 800 out
    // of a big object's whole program)
    let turns = n / 4u + count + 1u;
    for (var guard = 0u; guard < turns; guard = guard + 1u) {
        if (pc + 4u > end) {
            if (li < count) {
                let l = u32(o.roff.x) + rdata[first + li] * 2u;
                pc = rdata[l];
                end = min(rdata[l + 1u], n);
                li = li + 1u;
                p = pw;
                sc = 1.0;
                continue;
            }
            break;
        }
        let w0 = code[pc];
        let op = u32(w0.x);
        if (op == OP_END) {
            break;
        }
        var next = pc + 4u;
        switch op {
            case 1u: {
                if (sp < 16u) {
                    stack[sp] = vec2<f32>(EMPTY_DIST, 0.0);
                    sp = sp + 1u;
                }
            }
            case 9u: {
                let b = code[pc + 1u];
                let bd = length(pw - b.xyz) - b.w;
                var a = EMPTY_DIST;
                if (sp > 0u) {
                    a = stack[sp - 1u].x;
                }
                if (bd > abs(a) + w0.z + 0.5) {
                    var neutral = EMPTY_DIST;
                    if (u32(w0.y) == 2u) {
                        neutral = bd;
                    }
                    if (sp < 16u) {
                        stack[sp] = vec2<f32>(neutral, 0.0);
                        sp = sp + 1u;
                    }
                    next = pc + (u32(w0.w) + 1u) * 4u;
                }
            }
            case 2u: {
                p = pw;
                sc = 1.0;
            }
            case 3u: {
                let r0 = code[pc + 1u];
                let r1 = code[pc + 2u];
                let r2 = code[pc + 3u];
                let p4 = vec4<f32>(p, 1.0);
                p = vec3<f32>(dot(r0, p4), dot(r1, p4), dot(r2, p4));
                sc = sc * w0.y;
            }
            case 4u: {
                let cnt = max(w0.y, 1.0);
                let axis = u32(w0.z);
                var u = p.x;
                var v = p.y;
                if (axis == 0u) {
                    u = p.y;
                    v = p.z;
                } else if (axis == 1u) {
                    u = p.z;
                    v = p.x;
                }
                let sector = TAU / cnt;
                let a = atan2(v, u);
                let a2 = a + sector * 0.5;
                var a3 = a2 - sector * floor(a2 / sector) - sector * 0.5;
                if (w0.w > 0.5 && cnt > 1.5) {
                    a3 = a3 - select(-sector, sector, a3 >= 0.0);
                }
                let l = sqrt(u * u + v * v);
                let nu = l * cos(a3);
                let nv = l * sin(a3);
                if (axis == 0u) {
                    p.y = nu;
                    p.z = nv;
                } else if (axis == 1u) {
                    p.z = nu;
                    p.x = nv;
                } else {
                    p.x = nu;
                    p.y = nv;
                }
            }
            case 5u: {
                let cnt = max(w0.y, 1.0);
                let stp = code[pc + 1u].xyz;
                let origin = code[pc + 2u].xyz;
                let ss = dot(stp, stp);
                if (ss > 1e-9) {
                    let uu = dot(p - origin, stp) / ss;
                    var t = clamp(round(uu), 0.0, cnt - 1.0);
                    if (w0.z > 0.5) {
                        t = clamp(t + select(-1.0, 1.0, uu > t), 0.0, cnt - 1.0);
                    }
                    p = p - stp * t;
                }
            }
            case 6u: {
                // 1: folded onto the + side, -1: onto the − side
                if (w0.y > 0.5) {
                    p.x = abs(p.x);
                } else if (w0.y < -0.5) {
                    p.x = -abs(p.x);
                }
                if (w0.z > 0.5) {
                    p.y = abs(p.y);
                } else if (w0.z < -0.5) {
                    p.y = -abs(p.y);
                }
                if (w0.w > 0.5) {
                    p.z = abs(p.z);
                } else if (w0.w < -0.5) {
                    p.z = -abs(p.z);
                }
            }
            case 7u: {
                let d = eval_prim(pc, p) * sc;
                if (sp < 16u) {
                    stack[sp] = vec2<f32>(d, w0.z);
                    sp = sp + 1u;
                }
            }
            case 8u: {
                if (sp >= 2u) {
                    let b = stack[sp - 1u];
                    let a = stack[sp - 2u];
                    sp = sp - 1u;
                    // local junction fillets: a larger blend near their curves
                    var wc = w0;
                    let wz = code[pc + 2u];
                    if (wz.y > 0.5) {
                        wc.z = zone_k(w0.z, u32(wz.x), u32(wz.y), pw);
                    }
                    stack[sp - 1u] = combine(a, b, wc, code[pc + 1u]);
                }
            }
            default: {}
        }
        pc = next;
    }
    if (sp == 0u) {
        return vec2<f32>(EMPTY_DIST, 0.0);
    }
    if (count > 0u) {
        return stack[sp - 1u];
    }
    return stack[0];
}

// the field at p (the scene's space) as this pixel reads it: its region's
// links, no higher than the margin, or the region's lower bound when no
// link reaches it (`Regions::eval`); without regions, the tile's program
fn run_at(p: vec3<f32>) -> vec2<f32> {
    // one call of the interpreter whichever way (two calls inlined it twice
    // at each place the field is read)
    var start = tape;
    var first = 0u;
    var count = 0u;
    if (o.rdim.x > 0.5) {
        let q = (p - o.rlo.xyz) / o.rlo.w;
        let c = vec3<u32>(clamp(floor(q), vec3<f32>(0.0), o.rdim.xyz - vec3<f32>(1.0)));
        let r = (c.z * u32(o.rdim.y) + c.y) * u32(o.rdim.x) + c.x;
        first = rdata[r * 2u];
        count = rdata[r * 2u + 1u];
        if (count == 0u) {
            evals = evals + 1u;
            return vec2<f32>(bitcast<f32>(first), 0.0);
        }
        start = 0u;
    }
    var v = exec(start, first, count, p);
    if (count > 0u) {
        v.x = min(v.x, o.rdim.w);
    }
    return v;
}


fn sdf_box_hit(ro: vec3<f32>, rd: vec3<f32>, lo: vec3<f32>, hi: vec3<f32>) -> vec2<f32> {
    let inv = 1.0 / rd;
    let t0 = (lo - ro) * inv;
    let t1 = (hi - ro) * inv;
    let tmin = min(t0, t1);
    let tmax = max(t0, t1);
    return vec2<f32>(max(max(tmin.x, tmin.y), max(tmin.z, 0.0)), min(min(tmax.x, tmax.y), tmax.z));
}

struct SOut {
    @builtin(position) clip: vec4<f32>,
    @location(0) wpos: vec3<f32>,
};

// the scene's box: 6 faces of 2 triangles
@vertex fn vs_sdf(@builtin(vertex_index) vi: u32) -> SOut {
    var tri = array<u32, 6>(0u, 1u, 2u, 0u, 2u, 3u);
    var uvs = array<vec2<f32>, 4>(vec2<f32>(-1.0, -1.0), vec2<f32>(1.0, -1.0), vec2<f32>(1.0, 1.0), vec2<f32>(-1.0, 1.0));
    let f = vi / 6u;
    let uv = uvs[tri[vi % 6u]];
    let a = f / 2u;
    var q = vec3<f32>(0.0);
    q[a] = select(-1.0, 1.0, (f & 1u) == 1u);
    q[(a + 1u) % 3u] = uv.x;
    q[(a + 2u) % 3u] = uv.y;
    let lp = mix(o.lo.xyz, o.hi.xyz, q * 0.5 + vec3<f32>(0.5));
    let wp = (o.m * vec4<f32>(lp, 1.0)).xyz;
    var out: SOut;
    out.clip = project(wp);
    out.wpos = wp;
    return out;
}

struct SFrag {
    @location(0) color: vec4<f32>,
    @builtin(frag_depth) depth: f32,
    @builtin(sample_mask) mask: u32,
};

// the tile of the view a world point is seen in: (its program's start,
// −1 when nothing meets it; the rays' stretch from, to)
fn tile_at(wp: vec3<f32>) -> vec4<f32> {
    if (o.tiles.x <= 0.0) {
        return vec4<f32>(0.0, 0.0, 1e30, 0.0);
    }
    let d = wp - u.eye.xyz;
    let z = max(dot(d, u.fwd.xyz), 1e-6);
    let k = u.view.y * 0.5 / (z * u.eye.w);
    let px = vec2<f32>(u.view.z + dot(d, u.right.xyz) * k, u.view.w - dot(d, u.up.xyz) * k);
    let tx = clamp(i32(floor(px.x / o.tiles.x)), 0, i32(o.tiles.y) - 1);
    let ty = clamp(i32(floor(px.y / o.tiles.x)), 0, i32(o.tiles.z) - 1);
    return tiles[u32(ty) * u32(o.tiles.y) + u32(tx)];
}

// a lower bound of the field at p (the scene's space) read on the grid of
// bricks (`forme_core::bricks::Bricks::bound`); −1 where only the program
// can tell (inside the surface, off the grid, no grid)
fn grid_bound(p: vec3<f32>) -> f32 {
    let h = o.glo.w;
    if (h <= 0.0) {
        return -1.0;
    }
    let q = (p - o.glo.xyz) / h;
    let dims = o.gdim.xyz;
    if (any(q < vec3<f32>(0.0)) || any(q >= dims)) {
        return -1.0;
    }
    let c = floor(q);
    let cv = cells[u32(c.x + dims.x * (c.y + dims.y * c.z))];
    if (cv.y < 0.0) {
        if (cv.x <= 0.0) {
            return -1.0;
        }
        return cv.x - length(p - (o.glo.xyz + (c + vec3<f32>(0.5)) * h));
    }
    let n = o.gdim.w;
    let f = (q - c) * (n - 1.0);
    let i0 = min(floor(f), vec3<f32>(n - 2.0));
    let w = f - i0;
    let ni = u32(n);
    let k = u32(cv.y) * ni * ni * ni + u32(i0.x) + ni * (u32(i0.y) + ni * u32(i0.z));
    let x00 = mix(bricks[k], bricks[k + 1u], w.x);
    let x10 = mix(bricks[k + ni], bricks[k + ni + 1u], w.x);
    let x01 = mix(bricks[k + ni * ni], bricks[k + ni * ni + 1u], w.x);
    let x11 = mix(bricks[k + ni * ni + ni], bricks[k + ni * ni + ni + 1u], w.x);
    let v = mix(mix(x00, x10, w.y), mix(x01, x11, w.y), w.z) - h / (n - 1.0);
    return select(-1.0, v, v > 0.0);
}

// one ray marched in the scene's space from t0 to t1 (world mm along it):
// x = t, y = 1 when it hit, z = its closest approach to the surface in
// pixels, w = where a ray next to it can start (the last place it was well
// clear of the surface before that approach). Far from the surface the grid
// gives the steps; near it the program, over-relaxed (Keinert et al. 2014,
// « Enhanced Sphere Tracing »): steps of 1.5 d, the step taken back to a
// plain one when the next sphere does not reach the last.
fn sdf_march(ro: vec3<f32>, rd: vec3<f32>, t0: f32, t1: f32, px: f32, steps: u32) -> vec4<f32> {
    let smin = max(o.lo.w, 1e-4);
    var t = t0;
    var close = 1e9;
    var clear = t0;
    var safe = t0;
    var omega = 1.5;
    var tp = t0;        // the last point the program was read at
    var dp = 0.0;       // what it read there
    var runs = 0u;
    for (var k = 0u; k < 512u; k = k + 1u) {
        if (t > t1 || runs >= steps) {
            break;
        }
        let p = ro + rd * t;
        let foot = max(t * px, 1e-4);
        let g = grid_bound(p) * smin;
        if (g > foot * 2.0) {
            clear = t;
            tp = t;
            dp = 0.0;
            t = t + g;
            continue;
        }
        let d = run_at(p).x * smin;
        runs = runs + 1u;
        // the relaxed step went past the surface, or its sphere leaves a
        // gap: back to the plain step from the point before
        if (omega > 1.0 && dp > 0.0 && (d < 0.0 || d + dp < t - tp)) {
            omega = 1.0;
            t = tp + dp * 0.95;
            dp = 0.0;
            continue;
        }
        if (d / foot < close) {
            close = d / foot;
            safe = clear;
        }
        if (d < max(0.002, foot * 0.3)) {
            return vec4<f32>(t, 1.0, close, safe);
        }
        if (d > foot * 2.0) {
            clear = t;
        }
        tp = t;
        dp = d;
        t = t + d * select(0.95, omega, omega > 1.0);
    }
    return vec4<f32>(t, 0.0, close, safe);
}

// MSAA 4x standard sample places, from the pixel's centre (y down)
fn sample_off(k: u32) -> vec2<f32> {
    var s = array<vec2<f32>, 4>(vec2<f32>(-0.125, -0.375), vec2<f32>(0.375, -0.125), vec2<f32>(-0.375, 0.125), vec2<f32>(0.125, 0.375));
    return s[k];
}

struct SHit {
    m: MOut,
    mask: u32,
};

fn sdf_hit(i: SOut) -> SHit {
    var none: SHit;
    none.mask = 0u;
    let eye = u.eye.xyz;
    let rdw = normalize(i.wpos - eye);
    let ro = (o.inv * vec4<f32>(eye, 1.0)).xyz;
    let rd = (o.inv * vec4<f32>(rdw, 0.0)).xyz;
    // t counts world mm along the ray in both spaces
    let span = sdf_box_hit(ro, rd, o.lo.xyz, o.hi.xyz);
    let tw = length(i.wpos - eye);
    // the box's far side only: each pixel marched once, the eye inside too
    if (span.x > 0.0 && abs(tw - span.x) < abs(tw - span.y)) {
        return none;
    }
    // the tile's program: only the shapes whose boxes its rays meet, from
    // where the nearest of them begins to where the last ends
    let tl = tile_at(i.wpos);
    if (tl.x < 0.0) {
        return none;
    }
    tape = u32(tl.x);
    let px = u.eye.w / (u.view.y * 0.5);
    let smin = max(o.lo.w, 1e-4);
    let steps = u32(o.info.z);
    let c = sdf_march(ro, rd, max(span.x, tl.y), min(span.y, tl.z), px, steps);
    // the silhouette anti-aliased: each MSAA sample of a pixel near the
    // surface's outline is covered only when its own ray meets the surface
    // (a 1-pixel-wide band; inside it one march per sample, begun where the
    // pixel's ray was still well clear)
    var mask = 0u;
    var t = c.x;
    var rdh = rdw;
    // a hit: a sample whose point at that depth lies off the surface by more
    // than a third of a pixel is marched on its own; missed by less than a
    // pixel and a half: its samples may meet it. One loop for both, one
    // march and one read of the field in it (`once`)
    let hit = c.y > 0.5;
    if (hit || c.z < 1.5) {
        if (hit) {
            mask = 15u;
        }
        let z = select(max(dot(rdw * c.x, u.fwd.xyz), 1e-3), dot(rdw * c.x, u.fwd.xyz), hit);
        var first = true;
        for (var k = 0u; k < once(4u); k = k + 1u) {
            let off = sample_off(k);
            let sw = eye + rdw * c.x + (u.right.xyz * off.x - u.up.xyz * off.y) * (z * px);
            var go = !hit;
            if (hit) {
                let sd = run_at((o.inv * vec4<f32>(sw, 1.0)).xyz).x * smin;
                go = sd > z * px * 0.3;
            }
            if (go) {
                let srw = normalize(sw - eye);
                let srd = (o.inv * vec4<f32>(srw, 0.0)).xyz;
                let ss = sdf_box_hit(ro, srd, o.lo.xyz, o.hi.xyz);
                let h = sdf_march(ro, srd, max(max(ss.x, tl.y), c.w), min(ss.y, tl.z), px, steps);
                if (hit) {
                    if (h.y < 0.5) {
                        mask = mask & ~(1u << k);
                    }
                } else if (h.y > 0.5) {
                    mask = mask | (1u << k);
                    if (first) {
                        first = false;
                        t = h.x;
                        rdh = srw;
                    }
                }
            }
        }
    }
    if (mask == 0u) {
        return none;
    }
    let rdl = (o.inv * vec4<f32>(rdh, 0.0)).xyz;
    let pl = ro + rdl * t;
    let e = max(0.004, t * px * 0.5) / smin;
    // the point itself (its material), then the tetrahedron's four for the
    // normal, in one loop (`once`)
    var tet = array<vec3<f32>, 5>(vec3<f32>(0.0), vec3<f32>(1.0, -1.0, -1.0), vec3<f32>(-1.0, -1.0, 1.0), vec3<f32>(-1.0, 1.0, -1.0), vec3<f32>(1.0, 1.0, 1.0));
    var r = vec2<f32>(0.0);
    var nl = vec3<f32>(0.0);
    for (var k = 0u; k < once(5u); k = k + 1u) {
        let kk = tet[min(k, 4u)];
        let v = run_at(pl + kk * e);
        if (k == 0u) {
            r = v;
        } else {
            nl = nl + kk * v.x;
        }
    }
    // normals go to the world by the inverse transpose (a gradient that
    // cancels out or is not a number, at a sharp rim: the ray's way back,
    // not a black pixel)
    let ng = (transpose(o.inv) * vec4<f32>(nl, 0.0)).xyz;
    let nw = select(-rdh, normalize(ng), dot(ng, ng) > 1e-20);
    let wp = eye + rdh * t;
    let slot = min(u32(r.y + 0.5), u32(o.info.y) - 1u);
    var m: MOut;
    m.clip = project(wp);
    m.nrm = nw;
    m.wpos = wp;
    m.face = u32(o.info.x) + slot;
    m.dev = 1e9;
    var h: SHit;
    h.m = m;
    h.mask = mask;
    return h;
}

// the harness's heat view: the field evaluations of a pixel, blue (few) to
// green, yellow and red (120 and more)
fn heat(n: u32) -> vec3<f32> {
    let x = clamp(f32(n) / 120.0, 0.0, 1.0);
    let a = vec3<f32>(0.02, 0.05, 0.6);
    let b = vec3<f32>(0.05, 0.7, 0.1);
    let c = vec3<f32>(0.9, 0.8, 0.05);
    let d = vec3<f32>(0.9, 0.05, 0.02);
    if (x < 0.25) {
        return mix(a, b, x / 0.25);
    }
    if (x < 0.5) {
        return mix(b, c, (x - 0.25) / 0.25);
    }
    return mix(c, d, (x - 0.5) / 0.5);
}

fn sdf_color(h: SHit) -> vec4<f32> {
    if (o.hi.w > 0.5) {
        return vec4<f32>(heat(evals), 1.0);
    }
    return vec4<f32>(shade(h.m), 1.0);
}

// opaque materials
@fragment fn fs_sdf(i: SOut) -> SFrag {
    let h = sdf_hit(i);
    var out: SFrag;
    // every material drawn opaque (Romain 8 Dec.: the see-through pass
    // marched each object twice; "Supprime simplement la transparence")
    if (h.mask == 0u) {
        // the heat view shows the rays that met nothing too
        if (o.hi.w < 0.5 || evals == 0u) {
            discard;
        }
        out.color = vec4<f32>(heat(evals), 1.0);
        out.depth = 0.99999;
        out.mask = 15u;
        return out;
    }
    out.color = sdf_color(h);
    out.depth = clamp(h.m.clip.z / max(h.m.clip.w, 1e-6), 0.0, 1.0);
    out.mask = h.mask;
    return out;
}


// at a lower resolution (Romain 8 Dec., 11 h 19: 1:2, 1:4): the colour and
// the depth into their own targets, scaled up onto the view by `sdf_up.wgsl`
struct SLow {
    @location(0) color: vec4<f32>,
    @location(1) z: vec4<f32>,
    @builtin(frag_depth) depth: f32,
};

@fragment fn fs_sdf_low(i: SOut) -> SLow {
    let h = sdf_hit(i);
    var out: SLow;
    if (h.mask == 0u) {
        if (o.hi.w < 0.5 || evals == 0u) {
            discard;
        }
        out.color = vec4<f32>(heat(evals), 1.0);
        out.z = vec4<f32>(0.99999, 0.0, 0.0, 1.0);
        out.depth = 0.99999;
        return out;
    }
    let d = clamp(h.m.clip.z / max(h.m.clip.w, 1e-6), 0.0, 1.0);
    out.color = sdf_color(h);
    out.z = vec4<f32>(d, 0.0, 0.0, 1.0);
    out.depth = d;
    return out;
}
