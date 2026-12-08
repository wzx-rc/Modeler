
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
    hi: vec4<f32>,       // scene box max
    info: vec4<f32>,     // x = first face slot, y = slot count, z = max steps
};
@group(1) @binding(0) var<uniform> o: ObjU;
@group(1) @binding(1) var<storage, read> code: array<vec4<f32>>;
@group(1) @binding(2) var<storage, read> aux: array<vec4<f32>>;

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

fn aux_pt(k: u32) -> vec2<f32> {
    let v = aux[k / 2u];
    if ((k & 1u) == 0u) {
        return v.xy;
    }
    return v.zw;
}

fn sd_polygon(off: u32, count: u32, p: vec2<f32>) -> f32 {
    let v0 = aux_pt(off);
    var d = dot(p - v0, p - v0);
    var s = 1.0;
    var j = count - 1u;
    for (var i = 0u; i < count; i = i + 1u) {
        let vi = aux_pt(off + i);
        let vj = aux_pt(off + j);
        let e = vj - vi;
        let w = p - vi;
        let b = w - e * clamp(dot(w, e) / max(dot(e, e), 1e-12), 0.0, 1.0);
        d = min(d, dot(b, b));
        let c1 = p.y >= vi.y;
        let c2 = p.y < vj.y;
        let c3 = e.x * w.y > e.y * w.x;
        if ((c1 && c2 && c3) || (!c1 && !c2 && !c3)) {
            s = -s;
        }
        j = i;
    }
    return s * sqrt(d);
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
    if (abs(taper) > 1e-4 && kind != 8u) {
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
                    d = sd_polygon(off, count, q) - rnd;
                } else {
                    let d2 = sd_polygon(off, count, p.xy);
                    d = extrude(d2 + rnd, abs(p.z) - size.z + rnd) - rnd;
                }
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

// Runs the program starting at vec4 index `start`. Returns (distance, material).
fn run(start: u32, pw: vec3<f32>) -> vec2<f32> {
    var stack: array<vec2<f32>, 16>;
    var sp = 0u;
    var p = pw;
    var sc = 1.0;
    var pc = start;
    let n = arrayLength(&code);
    for (var guard = 0u; guard < 4096u; guard = guard + 1u) {
        if (pc + 4u > n) {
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
                if (w0.y > 0.5) {
                    p.x = abs(p.x);
                }
                if (w0.z > 0.5) {
                    p.y = abs(p.y);
                }
                if (w0.w > 0.5) {
                    p.z = abs(p.z);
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
    return stack[0];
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

// one ray marched in the scene's space from t0: x = t, y = 1 when it hit,
// z = the ray's closest approach to the surface in pixels
fn sdf_march(ro: vec3<f32>, rd: vec3<f32>, t0: f32, t1: f32, px: f32, steps: u32) -> vec3<f32> {
    let smin = max(o.lo.w, 1e-4);
    var t = t0;
    var close = 1e9;
    for (var k = 0u; k < steps; k = k + 1u) {
        let d = run(0u, ro + rd * t).x * smin;
        let foot = max(t * px, 1e-4);
        close = min(close, d / foot);
        if (d < max(0.002, foot * 0.2)) {
            return vec3<f32>(t, 1.0, close);
        }
        t = t + d * 0.95;
        if (t > t1) {
            break;
        }
    }
    return vec3<f32>(t, 0.0, close);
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
    let eye = u.eye.xyz;
    let rdw = normalize(i.wpos - eye);
    let ro = (o.inv * vec4<f32>(eye, 1.0)).xyz;
    let rd = (o.inv * vec4<f32>(rdw, 0.0)).xyz;
    // t counts world mm along the ray in both spaces
    let span = sdf_box_hit(ro, rd, o.lo.xyz, o.hi.xyz);
    let tw = length(i.wpos - eye);
    // the box's far side only: each pixel marched once, the eye inside too
    if (span.x > 0.0 && abs(tw - span.x) < abs(tw - span.y)) {
        var none0: SHit;
        none0.mask = 0u;
        return none0;
    }
    let px = u.eye.w / (u.view.y * 0.5);
    let smin = max(o.lo.w, 1e-4);
    let steps = u32(o.info.z);
    let c = sdf_march(ro, rd, span.x, span.y, px, steps);
    // the silhouette anti-aliased: each MSAA sample of a pixel near the
    // surface's outline is covered only when its own ray meets the surface
    // (a 1-pixel-wide band; inside it one march per sample)
    var mask = 0u;
    var t = c.x;
    var rdh = rdw;
    if (c.y > 0.5) {
        mask = 15u;
        // a sample whose point at that depth lies off the surface by more
        // than a third of a pixel is marched on its own
        let z = dot(rdw * t, u.fwd.xyz);
        for (var k = 0u; k < 4u; k = k + 1u) {
            let off = sample_off(k);
            let sw = eye + rdw * t + (u.right.xyz * off.x - u.up.xyz * off.y) * (z * px);
            let sd = run(0u, (o.inv * vec4<f32>(sw, 1.0)).xyz).x * smin;
            if (sd > z * px * 0.3) {
                let srw = normalize(sw - eye);
                let srd = (o.inv * vec4<f32>(srw, 0.0)).xyz;
                let ss = sdf_box_hit(ro, srd, o.lo.xyz, o.hi.xyz);
                let h = sdf_march(ro, srd, ss.x, ss.y, px, steps);
                if (h.y < 0.5) {
                    mask = mask & ~(1u << k);
                }
            }
        }
    } else if (c.z < 1.5) {
        // missed by less than a pixel and a half: its samples may meet it
        let z = max(dot(rdw * c.x, u.fwd.xyz), 1e-3);
        var first = true;
        for (var k = 0u; k < 4u; k = k + 1u) {
            let off = sample_off(k);
            let sw = eye + rdw * c.x + (u.right.xyz * off.x - u.up.xyz * off.y) * (z * px);
            let srw = normalize(sw - eye);
            let srd = (o.inv * vec4<f32>(srw, 0.0)).xyz;
            let ss = sdf_box_hit(ro, srd, o.lo.xyz, o.hi.xyz);
            let h = sdf_march(ro, srd, ss.x, ss.y, px, steps);
            if (h.y > 0.5) {
                mask = mask | (1u << k);
                if (first) {
                    first = false;
                    t = h.x;
                    rdh = srw;
                }
            }
        }
    }
    var none: SHit;
    none.mask = 0u;
    if (mask == 0u) {
        return none;
    }
    let rdl = (o.inv * vec4<f32>(rdh, 0.0)).xyz;
    let pl = ro + rdl * t;
    let r = run(0u, pl);
    let e = max(0.004, t * px * 0.5) / smin;
    let k1 = vec3<f32>(1.0, -1.0, -1.0);
    let k2 = vec3<f32>(-1.0, -1.0, 1.0);
    let k3 = vec3<f32>(-1.0, 1.0, -1.0);
    let k4 = vec3<f32>(1.0, 1.0, 1.0);
    let nl = k1 * run(0u, pl + k1 * e).x + k2 * run(0u, pl + k2 * e).x + k3 * run(0u, pl + k3 * e).x + k4 * run(0u, pl + k4 * e).x;
    // normals go to the world by the inverse transpose
    let nw = normalize((transpose(o.inv) * vec4<f32>(nl, 0.0)).xyz);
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

// opaque materials
@fragment fn fs_sdf(i: SOut) -> SFrag {
    let h = sdf_hit(i);
    // every material drawn opaque (Romain 8 Dec.: the see-through pass
    // marched each object twice; "Supprime simplement la transparence")
    if (h.mask == 0u) {
        discard;
    }
    var out: SFrag;
    out.color = vec4<f32>(shade(h.m), 1.0);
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
    if (h.mask == 0u) {
        discard;
    }
    let d = clamp(h.m.clip.z / max(h.m.clip.w, 1e-6), 0.0, 1.0);
    var out: SLow;
    out.color = vec4<f32>(shade(h.m), 1.0);
    out.z = vec4<f32>(d, 0.0, 0.0, 1.0);
    out.depth = d;
    return out;
}
