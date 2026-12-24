#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

constant uint kWidth = 32;  // quads per side of the sheet: 1,089 vertices, 2,048 triangles
constant uint kKeys = 3;
constant uint kQuads = 64;

// The sheet is the plane z = p.x + p.y * x + p.z * y. It has other coefficients at every keyframe.
constant float3 kPlanes[2][kKeys] = {
    { float3(0.0f, 0.3f, -0.2f), float3(0.6f, -0.5f, 0.1f), float3(-0.4f, 0.2f, 0.4f) },
    { float3(0.5f, -0.1f, 0.6f), float3(-0.3f, 0.4f, 0.0f), float3(0.2f, 0.0f, -0.5f) },
};
constant float kLifts[kKeys] = { 0.0f, 0.4f, -0.3f };

// Keyframes are evenly spaced over the times 0 to 1. Outside, the nearest one holds.
static uint key_at(float time, thread float &f) {
    float u = saturate(time) * float(kKeys - 1);
    uint k = min(uint(u), kKeys - 2);
    f = u - float(k);
    return k;
}

kernel void motion_indices(device packed_uint3 *tri [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    uint q = i / 2, a = q / kWidth * (kWidth + 1) + q % kWidth;
    tri[i] = i % 2 ? packed_uint3(a + kWidth + 2, a + kWidth + 1, a + 1) : packed_uint3(a, a + 1, a + kWidth + 1);
}

// Keyframe params[1] of plane set params[0], 16 bytes per vertex.
kernel void motion_sheet(device packed_float4 *v [[buffer(0)]], constant uint *params [[buffer(11)]],
                         uint i [[thread_position_in_grid]]) {
    if (i >= (kWidth + 1) * (kWidth + 1)) return;
    float2 q = float2(i % (kWidth + 1), i / (kWidth + 1)) * (2.0f / kWidth) - 1.0f;
    v[i] = float4(q, dot(kPlanes[params[0]][params[1]], float3(1.0f, q)), 0.0f);
}

// Columns x, y and the position of a quad that turns, grows and moves.
struct Pose { float3 x, y, z, at; };
static Pose pose(uint set, uint key, uint i) {
    float3 r = fract(float3(0.7548777f, 0.5698403f, 0.3176722f) * float(i + 1 + 17 * set));
    float a = 6.2831853f * r.z + 0.5f * float(key), s = 0.2f + 0.03f * float(key), tilt = 0.6f * (r.x - 0.5f);
    float3 x = s * float3(cos(a), sin(a), tilt), y = s * float3(-sin(a), cos(a), 0.0f);
    return { x, y, float3(0.0f, 0.0f, s), 2.0f * r - 1.0f + 0.25f * float(key) * (r.yzx - 0.5f) };
}

kernel void motion_poses(device packed_float3 *m [[buffer(0)]], constant uint *params [[buffer(11)]],
                         uint i [[thread_position_in_grid]]) {
    Pose p = pose(params[0], params[1], i);
    m[4 * i] = p.x;
    m[4 * i + 1] = p.y;
    m[4 * i + 2] = p.z;
    m[4 * i + 3] = p.at;
}

// One instance of the sheet, lifted by a different amount at every keyframe.
kernel void motion_lift(device packed_float3 *m [[buffer(0)]], constant uint *params [[buffer(11)]],
                        uint i [[thread_position_in_grid]]) {
    if (i > 0) return;
    m[0] = float3(1.0f, 0.0f, 0.0f);
    m[1] = float3(0.0f, 1.0f, 0.0f);
    m[2] = float3(0.0f, 0.0f, 1.0f);
    m[3] = float3(0.0f, 0.0f, kLifts[params[1]]);
}

// Evenly spread numbers from 0 to 1, one column for each step.
static float4 spread(uint i) { return float4(i * uint4(3242174889u, 2447445414u, 2654435769u, 1779033704u)) * 0x1p-32f; }

static ray view(uint i) {
    float4 a = spread(i);
    ray r;
    r.origin = float3(2.2f * a.xy - 1.1f, 2.5f);
    r.direction = normalize(float3(0.6f * (a.zw - 0.5f), -1.0f));
    r.min_distance = 0.001f;
    r.max_distance = 100.0f;
    return r;
}
static float time_of(uint i) { return 1.2f * spread(i * i).x - 0.1f; }

// Counts the tested rays and those whose hit is wrong.
static void judge(device atomic_uint *count, bool good) {
    atomic_fetch_add_explicit(count, 1, memory_order_relaxed);
    if (!good) atomic_fetch_add_explicit(count + 1, 1, memory_order_relaxed);
}

// distance < 0 means a miss. Rays that pass the border closely are not judged.
static void judge_sheet(device atomic_uint *count, uint i, uint set, float lift, float distance) {
    ray r = view(i);
    float f;
    uint k = key_at(time_of(i), f);
    float3 p = mix(kPlanes[set][k], kPlanes[set][k + 1], f);
    float want = (dot(p, float3(1.0f, r.origin.xy)) + lift - r.origin.z) / (r.direction.z - dot(p.yz, r.direction.xy));
    float2 at = abs(r.origin.xy + want * r.direction.xy);
    float edge = max(at.x, at.y) - 1.0f;
    if (abs(edge) < 1e-3f) return;
    judge(count, edge > 0.0f ? distance < 0.0f : abs(distance - want) <= 1e-5f * want);
}

kernel void motion_trace_sheet(device atomic_uint *count [[buffer(0)]], acceleration_structure<primitive_motion> sheet [[buffer(1)]],
                               constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    intersector<triangle_data, primitive_motion> it;
    auto h = it.intersect(view(i), sheet, time_of(i));
    judge_sheet(count + 2 * params[1], i, params[0], 0.0f, h.type == intersection_type::triangle ? h.distance : -1.0f);
}

kernel void motion_trace_static(device atomic_uint *count [[buffer(0)]], acceleration_structure<instancing, primitive_motion> world [[buffer(1)]],
                                constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    intersector<triangle_data, instancing, primitive_motion> it;
    auto h = it.intersect(view(i), world, 1u, time_of(i));
    judge_sheet(count + 2 * params[1], i, params[0], kLifts[1], h.type == intersection_type::triangle ? h.distance : -1.0f);
}

kernel void motion_trace_moving(device atomic_uint *count [[buffer(0)]],
                                acceleration_structure<instancing, primitive_motion, instance_motion> world [[buffer(1)]],
                                constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    intersector<triangle_data, instancing, primitive_motion, instance_motion> it;
    auto h = it.intersect(view(i), world, 1u, time_of(i));
    float f;
    uint k = key_at(time_of(i), f);
    judge_sheet(count + 2 * params[1], i, params[0], mix(kLifts[k], kLifts[k + 1], f), h.type == intersection_type::triangle ? h.distance : -1.0f);
}

// The nearest of all quads by brute force: solve at + x * p.x + y * p.y = origin + s * direction.
kernel void motion_trace_quads(device atomic_uint *count [[buffer(0)]], acceleration_structure<instancing, instance_motion> world [[buffer(1)]],
                               constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    ray r = view(i);
    float f, best = INFINITY;
    uint k = key_at(time_of(i), f), id = ~0u;
    for (uint j = 0; j < kQuads; ++j) {
        Pose a = pose(params[0], k, j), b = pose(params[0], k + 1, j);
        float3 x = mix(a.x, b.x, f), y = mix(a.y, b.y, f), o = r.origin - mix(a.at, b.at, f), n = cross(x, y);
        float s = -dot(o, n) / dot(r.direction, n);
        float3 p = o + s * r.direction, u = cross(y, n), v = cross(n, x);
        float edge = max(abs(dot(p, u) / dot(x, u)), abs(dot(p, v) / dot(y, v))) - 1.0f;
        if (abs(edge) < 2e-3f) return;
        if (edge < 0.0f && s > 0.0f && s < best) { best = s; id = j; }
    }
    intersector<triangle_data, instancing, instance_motion> it;
    auto h = it.intersect(r, world, 1u, time_of(i));
    judge(count + 2 * params[1], h.type == intersection_type::triangle ? h.instance_id == id && abs(h.distance - best) <= 1e-5f * best : id == ~0u);
}
