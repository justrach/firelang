#include <metal_stdlib>
using namespace metal;

// The largest and the smallest level of a texture.
kernel void read_levels(texture2d<float> source [[texture(0)]], device float4 *out [[buffer(0)]],
                        constant uint *p [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    if (i >= 2) return;
    uint level = i * (source.get_num_mip_levels() - 1);
    out[p[0] * 2 + i] = source.read(uint2(0), level);
}
