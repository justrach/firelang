#include <metal_stdlib>
#include <metal_tensor>
#include <MetalPerformancePrimitives/MetalPerformancePrimitives.h>

using namespace metal;
using namespace mpp::tensor_ops;

kernel void probe_msl41_features(device uint *out [[buffer(0)]],
                                 uint gid [[thread_position_in_grid]]) {
    if (gid != 0u) return;
    uint mask = 0u;
#if defined(__HAVE_METAL_FP4_E2M1_FORMAT_TYPE__)
    mask |= 1u;
#endif
#if defined(__HAVE_TENSOR_MULTIPLANE__)
    mask |= 2u;
#endif
#if defined(__METAL_VERSION__) && (__METAL_VERSION__ >= 410)
    mask |= 4u;
#endif
    out[0] = mask;
#if defined(__METAL_VERSION__)
    out[1] = uint(__METAL_VERSION__);
#else
    out[1] = 0u;
#endif
}

#if defined(__HAVE_METAL_FP4_E2M1_FORMAT_TYPE__) && defined(__HAVE_TENSOR_MULTIPLANE__)
kernel void probe_fp4_e2m1_16x32(device half *a [[buffer(0)]],
                                 device uchar *b [[buffer(1)]],
                                 device uchar *s [[buffer(2)]],
                                 device float *c [[buffer(3)]]) {
    using ScaleTag = metal::tensor_blockwise<metal::tensor_plane_scales,
                                             device metal::metal_fp8_ue8m0_format,
                                             32, 1>;
    using ATensor = metal::tensor<device half, metal::dextents<int, 2>, metal::tensor_inline>;
    using BTensor = metal::tensor<device metal::metal_fp4_e2m1_format,
                                  metal::dextents<int, 2>, metal::tensor_inline, ScaleTag>;
    using CTensor = metal::tensor<device float, metal::dextents<int, 2>, metal::tensor_inline>;
    ATensor tA(a, metal::dextents<int, 2>(32, 16));
    BTensor tB(b, metal::dextents<int, 2>(32, 32), ScaleTag(s));
    CTensor tC(c, metal::dextents<int, 2>(32, 16), metal::array<int, 2>{1, 32});
    constexpr auto desc = matmul2d_descriptor(
        16, 32, static_cast<int>(metal::dynamic_extent),
        false, true, false, matmul2d_descriptor::mode::multiply);
    matmul2d<desc, execution_simdgroups<4>> op;
    op.run(tA, tB, tC);
}
#endif
