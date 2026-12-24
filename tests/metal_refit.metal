#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

constant uint kWidth = 64; // quads per side: 4,225 shared vertices, 8,192 triangles

// Shape params[0] of a waving sheet.
kernel void refit_vertices(device packed_float3 *v [[buffer(0)]], constant uint *params [[buffer(11)]],
                           uint i [[thread_position_in_grid]]) {
    if (i >= (kWidth + 1) * (kWidth + 1)) return;
    float2 q = float2(i % (kWidth + 1), i / (kWidth + 1)) * (2.0f / kWidth) - 1.0f;
    float s = 1.5f * params[0];
    v[i] = float3(q, 0.15f * sin(5.0f * q.x + s) * cos(4.0f * q.y - s));
}

kernel void refit_indices(device packed_uint3 *tri [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    uint q = i / 2, a = q / kWidth * (kWidth + 1) + q % kWidth;
    tri[i] = i % 2 ? packed_uint3(a + kWidth + 2, a + kWidth + 1, a + 1) : packed_uint3(a, a + 1, a + kWidth + 1);
}

// Column-major 4x3 transforms, scattered over the view and moved by params[0].
kernel void refit_transforms(device packed_float3 *m [[buffer(0)]], constant uint *params [[buffer(11)]],
                             uint i [[thread_position_in_grid]]) {
    float3 r = fract(float3(0.7548f, 0.5698f, 0.3176f) * float(i + 1));
    float a = 6.2831853f * r.z + 0.4f * params[0], c = 0.08f * cos(a), s = 0.08f * sin(a);
    m[4 * i] = float3(c, s, 0.0f);
    m[4 * i + 1] = float3(-s, c, 0.0f);
    m[4 * i + 2] = float3(0.0f, 0.0f, 0.08f);
    m[4 * i + 3] = 2.0f * r - 1.0f + 0.05f * float(params[0]);
}

// Evenly spread numbers from 0 to 1, one column for each step.
static float4 spread(uint i) { return float4(i * uint4(3242174889u, 2447445414u, 2654435769u, 1779033704u)) * 0x1p-32f; }

// The distance along ray 0 is the height it has lost since it started at 2.
static ray view(uint i) {
    float4 a = spread(i);
    ray r;
    r.origin = i ? float3(2.0f * a.xy - 1.0f, 2.0f) : float3(0.0f, 0.0f, 2.0f);
    r.direction = i ? normalize(float3(a.zw - 0.5f, -1.0f)) : float3(0.25f, 0.125f, -1.0f);
    r.min_distance = 0.001f;
    r.max_distance = 100.0f;
    return r;
}

// Two triangles may both claim a hit on their common edge, so there the primitive is left out.
struct Hit { float t; uint id; };
static Hit record(float t, uint instance, uint primitive, float2 b) {
    return { t, instance << 16 | (min3(b.x, b.y, 1.0f - b.x - b.y) < 1e-3f ? 0xffffu : primitive) };
}

kernel void refit_trace_mesh(device Hit *out [[buffer(0)]], primitive_acceleration_structure mesh [[buffer(1)]],
                             uint i [[thread_position_in_grid]]) {
    intersector<triangle_data> it;
    auto h = it.intersect(view(i), mesh);
    out[i] = h.type == intersection_type::triangle ? record(h.distance, 0, h.primitive_id, h.triangle_barycentric_coord) : Hit{ 0.0f, ~0u };
}

// Instances with mask 2 stay invisible.
kernel void refit_trace_instances(device Hit *out [[buffer(0)]], instance_acceleration_structure world [[buffer(1)]],
                                  uint i [[thread_position_in_grid]]) {
    intersector<triangle_data, instancing> it;
    auto h = it.intersect(view(i), world, 1u);
    out[i] = h.type == intersection_type::triangle ? record(h.distance, h.instance_id, h.primitive_id, h.triangle_barycentric_coord) : Hit{ 0.0f, ~0u };
}

// Counts the hits in a, then the rays whose hits differ in more than the last bits of the distance.
// Every fourth instance has mask 2, so a hit on one counts as different.
kernel void refit_compare(device const Hit *a [[buffer(0)]], device const Hit *b [[buffer(1)]],
                          device atomic_uint *count [[buffer(2)]], constant uint *params [[buffer(11)]],
                          uint i [[thread_position_in_grid]]) {
    Hit x = a[i], y = b[i];
    if (x.id == ~0u && y.id == ~0u) return;
    atomic_fetch_add_explicit(count + 2 * params[0], 1, memory_order_relaxed);
    if (x.id == y.id && (x.id >> 16) % 4 != 3 && abs(x.t - y.t) <= 1e-6f * x.t) return;
    atomic_fetch_add_explicit(count + 2 * params[0] + 1, 1, memory_order_relaxed);
}
