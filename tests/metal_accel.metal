#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

// Scene for metal_accel.fire. Mesh m is a height field over one unit square,
// between m/100 and m/100 + 1/4. A build that reads the data of another mesh,
// or data that is not there yet, changes what the rays hit.

// params: cells along one edge, mesh
kernel void accel_vertices(device packed_float3 *out [[buffer(0)]], constant uint *p [[buffer(11)]],
                           uint i [[thread_position_in_grid]]) {
    uint n = p[0], w = n + 1;
    if (i >= w * w) return;
    uint x = i % w, z = i / w;
    float bump = float((x * 7 + z * 13 + p[1] * 31) % 64) / 256.0f;
    out[i] = packed_float3(float(x) / float(n), float(p[1]) * 0.01f + bump, float(z) / float(n));
}

kernel void accel_indices(device uint *out [[buffer(0)]], constant uint *p [[buffer(11)]],
                          uint i [[thread_position_in_grid]]) {
    uint n = p[0], quad = i / 6;
    if (quad >= n * n) return;
    const uint corners[6] = { 0, 1, 2, 2, 1, 3 };
    uint c = corners[i % 6];
    out[i] = (quad / n + (c >> 1)) * (n + 1) + quad % n + (c & 1);
}

// Matches MTLAccelerationStructureInstanceDescriptor.
struct Instance {
    packed_float3 cols[4];
    uint options, mask, table_offset, mesh;
};

// params: instances. They stand in rows of 16.
kernel void accel_instances(device Instance *out [[buffer(0)]], constant uint *p [[buffer(11)]],
                            uint i [[thread_position_in_grid]]) {
    if (i >= p[0]) return;
    for (uint k = 0; k < 3; ++k) out[i].cols[k] = packed_float3(k == 0, k == 1, k == 2);
    out[i].cols[3] = packed_float3(float(i % 16), 0.0f, float(i / 16));
    out[i].options = 4; out[i].mask = 0xff; out[i].table_offset = 0; out[i].mesh = i;
}

struct Hit { float distance; uint instance, primitive, kind; };

// Sixteen rays along each side of a mesh, straight down. No ray meets an edge.
// params: instances
kernel void accel_trace(device Hit *hits [[buffer(0)]], instance_acceleration_structure scene [[buffer(9)]],
                        constant uint *p [[buffer(11)]], uint2 g [[thread_position_in_grid]]) {
    if (g.x >= 256 || g.y / 16 * 16 + g.x / 16 >= p[0]) return;
    ray r;
    r.origin = float3((float(g.x) + 0.37f) / 16.0f, 10.0f, (float(g.y) + 0.61f) / 16.0f);
    r.direction = float3(0.0f, -1.0f, 0.0f);
    r.min_distance = 0.0f; r.max_distance = 100.0f;
    intersector<triangle_data, instancing> it;
    it.assume_geometry_type(geometry_type::triangle);
    it.force_opacity(forced_opacity::opaque);
    auto h = it.intersect(r, scene, 0xff);
    hits[g.y * 256 + g.x] = Hit{ h.distance, h.instance_id, h.primitive_id, uint(h.type) };
}
