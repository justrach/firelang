#include <metal_stdlib>
using namespace metal;

struct Params {
    uint u[64];
};

// Writes X / 8 directly into the zero-copy IOSurface-backed FP16 buffer [1, H, 1, S].
kernel void ane_prep_x(device half *ane_x [[buffer(0)]],
                       constant Params &p [[buffer(11)]],
                       uint gid [[thread_position_in_grid]]) {
    uint H = p.u[0], S = p.u[1];
    uint total = H * S;
    if (gid < total) {
        uint h = gid / S;
        uint s = gid % S;
        int v = int((h * 19u + s * 23u + 7u) % 17u) - 8;
        // X = v * 0.125, X / 8 = v * 0.015625 (exact in FP16)
        ane_x[gid] = half(float(v) * 0.015625f);
    }
}

// Independent GPU compute work executed concurrently while ANE runs SwiGLU.
kernel void ane_gpu_work(device float *gpu_out [[buffer(0)]],
                         constant Params &p [[buffer(11)]],
                         uint gid [[thread_position_in_grid]]) {
    uint H = p.u[0], S = p.u[1];
    uint total = H * S;
    if (gid < total) {
        uint h = gid / S;
        uint s = gid % S;
        float acc = float(((h + s * 3u) % 13u) + 1u) * 0.25f;
        // Lightweight ALU work to overlap with ANE execution.
        for (uint k = 0u; k < p.u[2]; ++k) acc = fma(acc, 1.0f, 0.0f);
        gpu_out[gid] = acc;
    }
}

// Reads freshly written ANE IOSurface output + concurrent GPU partial after GPU-side aneWait(mode=1).
kernel void ane_combine_f32(device const half *ane_y [[buffer(0)]],
                            device const float *gpu_in [[buffer(1)]],
                            device float *out_f32 [[buffer(2)]],
                            constant Params &p [[buffer(11)]],
                            uint gid [[thread_position_in_grid]]) {
    uint total = p.u[0] * p.u[1];
    if (gid < total) {
        out_f32[gid] = float(ane_y[gid]) + (p.u[2] != 0u ? gpu_in[gid] : 0.0f);
    }
}
