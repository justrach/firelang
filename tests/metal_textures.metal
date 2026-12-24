#include <metal_stdlib>
using namespace metal;

// The four components of texel `first + i` of one mip level as float bits.
// `count` asks for the number of mip levels instead. The output has room for
// four texels.
struct Params { uint level, first, count; };

kernel void read_texels(texture2d<float> tex [[texture(0)]],
                        device uint4 *out [[buffer(0)]],
                        constant Params &p [[buffer(11)]],
                        uint i [[thread_position_in_grid]]) {
    if (i >= 4u) return;
    if (p.count) { out[i] = uint4(tex.get_num_mip_levels()); return; }
    uint texel = p.first + i, width = tex.get_width(p.level);
    out[i] = as_type<uint4>(tex.read(uint2(texel % width, texel / width), p.level));
}
