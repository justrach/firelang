#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

// No kernel here has a texture or acceleration structure argument. Everything
// is reached through ids that the program wrote into plain buffers.
struct TextureRef { texture2d<float> tex; };
struct World {
    instance_acceleration_structure scenes[3];
    primitive_acceleration_structure mesh;
    acceleration_structure<primitive_motion> swing;
};

// The four texels of every 2x2 texture in the table as packed bytes, or all
// ones for an empty entry. Both buffers have 512 entries.
kernel void read_textures(device const TextureRef *table [[buffer(0)]],
                          device uint4 *out [[buffer(1)]],
                          uint i [[thread_position_in_grid]]) {
    if (i >= 512u) return;
    texture2d<float> tex = table[i].tex;
    if (is_null_texture(tex)) { out[i] = uint4(~0u); return; }
    for (uint k = 0; k < 4u; ++k) {
        uint4 c = uint4(round(tex.read(uint2(k & 1u, k >> 1)) * 255.0f));
        out[i][k] = c.r | c.g << 8 | c.b << 16 | c.a << 24;
    }
}

template <typename Hit>
static uint hit_distance(Hit hit) {
    return hit.type == intersection_type::triangle ? as_type<uint>(hit.distance) : 0u;
}

static ray from_above(bool down) {
    return ray(float3(0.0f, 0.0f, 2.0f), float3(0.0f, 0.0f, down ? -1.0f : 1.0f), 0.01f, 10.0f);
}

// Trace towards -z and then towards +z, where there is nothing to hit. The
// answer is all ones for an empty entry. The output has room for 16 values.
kernel void trace_accels(device const World &world [[buffer(0)]],
                         device uint *out [[buffer(1)]],
                         uint i [[thread_position_in_grid]]) {
    if (i >= 8u) return;
    ray r = from_above(i < 4u);
    uint which = i % 4u;
    if (which == 3u) {
        intersector<triangle_data> trace;
        out[i] = hit_distance(trace.intersect(r, world.mesh));
    } else if (is_null_instance_acceleration_structure(world.scenes[which])) {
        out[i] = ~0u;
    } else {
        intersector<triangle_data, instancing> trace;
        out[i] = hit_distance(trace.intersect(r, world.scenes[which], 0xFF));
    }
}

// The same ray at the times 0, 1/2 and 1.
kernel void trace_swing(device const World &world [[buffer(0)]],
                        device uint *out [[buffer(1)]],
                        uint i [[thread_position_in_grid]]) {
    if (i >= 3u) return;
    intersector<triangle_data, primitive_motion> trace;
    out[i] = hit_distance(trace.intersect(from_above(true), world.swing, float(i) * 0.5f));
}
