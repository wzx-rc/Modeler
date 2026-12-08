// The SDF objects raymarched at a lower resolution, scaled up onto the
// view: each pixel takes its low pixel's colour and depth (none: nothing).
@group(0) @binding(0) var col: texture_2d<f32>;
@group(0) @binding(1) var zt: texture_2d<f32>;
// x, y: low size over full size
@group(0) @binding(2) var<uniform> k: vec4<f32>;

struct UpOut {
    @location(0) color: vec4<f32>,
    @builtin(frag_depth) depth: f32,
};

@vertex fn vs_up(@builtin(vertex_index) vi: u32) -> @builtin(position) vec4<f32> {
    let x = f32((vi << 1u) & 2u);
    let y = f32(vi & 2u);
    return vec4<f32>(x * 2.0 - 1.0, y * 2.0 - 1.0, 0.0, 1.0);
}

@fragment fn fs_up(@builtin(position) p: vec4<f32>) -> UpOut {
    let dims = vec2<i32>(textureDimensions(zt));
    let t = clamp(vec2<i32>(floor(p.xy * k.xy)), vec2<i32>(0), dims - vec2<i32>(1));
    let z = textureLoad(zt, t, 0).x;
    if (z >= 1.0) {
        discard;
    }
    var out: UpOut;
    out.color = textureLoad(col, t, 0);
    out.depth = z;
    return out;
}
