#include <metal_stdlib>
using namespace metal;

// The four components of texel `first + i` of one mip level as float bits.
// Mode 1 asks for the number of mip levels instead. Mode 2 takes one linear
// sample at the center of level 0, which for a 2 by 2 texture is the average
// of its texels. The output has room for four texels.
struct Params { uint level, first, mode; };

kernel void read_texels(texture2d<float> tex [[texture(0)]],
                        device uint4 *out [[buffer(0)]],
                        constant Params &p [[buffer(11)]],
                        uint i [[thread_position_in_grid]]) {
    if (i >= 4u) return;
    if (p.mode == 1u) { out[i] = uint4(tex.get_num_mip_levels()); return; }
    constexpr sampler center(coord::normalized, address::clamp_to_edge, filter::linear);
    if (p.mode == 2u) { out[i] = as_type<uint4>(tex.sample(center, float2(0.5f), level(0.0f))); return; }
    uint texel = p.first + i, width = tex.get_width(p.level);
    out[i] = as_type<uint4>(tex.read(uint2(texel % width, texel / width), p.level));
}
