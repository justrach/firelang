#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

constant uint kSide = 256; // quads per side: 66,049 vertices, 131,072 triangles
constant uint kView = 1024;

kernel void moving_indices(device packed_uint3 *tri [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    uint q = i / 2, a = q / kSide * (kSide + 1) + q % kSide;
    tri[i] = i % 2 ? packed_uint3(a + kSide + 2, a + kSide + 1, a + 1) : packed_uint3(a, a + 1, a + kSide + 1);
}

// A sheet that a whirl twists further and further, while waves run over it.
kernel void moving_vertices(device packed_float3 *v [[buffer(0)]], constant uint *params [[buffer(11)]],
                            uint i [[thread_position_in_grid]]) {
    if (i >= (kSide + 1) * (kSide + 1)) return;
    float2 q = float2(i % (kSide + 1), i / (kSide + 1)) * (2.0f / kSide) - 1.0f;
    float s = float(params[0]), a = 0.02f * s * exp(-3.0f * dot(q, q));
    float2 p = float2(q.x * cos(a) - q.y * sin(a), q.x * sin(a) + q.y * cos(a));
    v[i] = float3(p, 0.05f * sin(9.0f * q.x + 0.1f * s) * cos(8.0f * q.y - 0.07f * s));
}

// Instance 0 is the sheet itself. The others are small copies that fly over it.
struct Instance { packed_float3 x, y, z, at; uint options, mask, offset, mesh; };
kernel void moving_instances(device Instance *m [[buffer(0)]], constant uint *params [[buffer(11)]],
                             uint i [[thread_position_in_grid]]) {
    float3 r = fract(float3(0.7548777f, 0.5698403f, 0.3176722f) * float(i));
    float s = float(params[0]), a = 6.2831853f * r.z + 0.05f * s, k = 0.03f;
    float2 p = 2.0f * fract(r.xy + 0.004f * s * (r.yz - 0.5f)) - 1.0f;
    if (i == 0) m[i] = { float3(1, 0, 0), float3(0, 1, 0), float3(0, 0, 1), float3(0), 4, 1, 0, 0 };
    else m[i] = { k * float3(cos(a), sin(a), 0), k * float3(-sin(a), cos(a), 0), k * float3(0, 0, 1), float3(p, 0.1f + 0.4f * r.z), 4, 1, 0, 0 };
}

kernel void moving_mark() {}

// One ray from the eye and one more from the point it hits. The checksum covers the first ones.
kernel void moving_trace(device atomic_uint *sum [[buffer(0)]], instance_acceleration_structure world [[buffer(1)]],
                         constant uint *params [[buffer(11)]], uint2 p [[thread_position_in_grid]]) {
    ray r;
    r.origin = float3(0.0f, -1.6f, 1.8f);
    r.direction = normalize(float3((float2(p) + 0.5f) * (1.4f / kView) - 0.7f, -1.0f) + float3(0.0f, 0.8f, 0.0f));
    r.min_distance = 0.001f;
    r.max_distance = 100.0f;
    intersector<triangle_data, instancing> it;
    auto h = it.intersect(r, world);
    if (h.type == intersection_type::none) return;
    float2 q = fract(float2(0.7548777f, 0.5698403f) * float(p.x + 7 * p.y));
    float z = 1.0f - q.x, w = sqrt(1.0f - z * z);
    r.origin += h.distance * r.direction;
    r.direction = float3(w * cos(6.2831853f * q.y), w * sin(6.2831853f * q.y), z);
    r.min_distance = 1e-3f;
    it.accept_any_intersection(true);
    auto g = it.intersect(r, world);
    atomic_fetch_add_explicit(sum + params[0], 1 + h.primitive_id + (h.instance_id << 12), memory_order_relaxed);
    if (g.type != intersection_type::none) atomic_fetch_add_explicit(sum + params[0] + 128, 1, memory_order_relaxed);
}
