#include <metal_stdlib>
using namespace metal;

// Kernels for metal_batch.fire.

// The result depends on the order of the commands. Buffers have 256 words.
kernel void batch_step(device uint *x [[buffer(0)]], constant uint *p [[buffer(11)]],
                       uint i [[thread_position_in_grid]]) {
    if (i < 256) x[i] = 3u * x[i] + 1u + p[0] + i;
}

// The threadgroups of an indirect dispatch.
kernel void batch_groups(device uint *groups [[buffer(2)]], constant uint *p [[buffer(11)]],
                         uint i [[thread_position_in_grid]]) {
    if (i < 3) groups[i] = p[i];
}

// What a command can set: ten buffers to read, the parameters, the threadgroups
// and the threads in each.
kernel void batch_inputs(device const uint *b0 [[buffer(0)]], device const uint *b1 [[buffer(1)]],
                         device const uint *b2 [[buffer(2)]], device const uint *b3 [[buffer(3)]],
                         device const uint *b4 [[buffer(4)]], device const uint *b5 [[buffer(5)]],
                         device const uint *b6 [[buffer(6)]], device const uint *b7 [[buffer(7)]],
                         device const uint *b8 [[buffer(8)]], device const uint *b9 [[buffer(9)]],
                         device uint *out [[buffer(10)]], constant uint *p [[buffer(11)]],
                         uint3 groups [[threadgroups_per_grid]], uint3 size [[threads_per_threadgroup]],
                         uint3 at [[thread_position_in_grid]]) {
    const uint first[10] = { *b0, *b1, *b2, *b3, *b4, *b5, *b6, *b7, *b8, *b9 };
    uint3 grid = groups * size;
    uint i = (at.z * grid.y + at.y) * grid.x + at.x;
    if (i < 10) out[i] = first[i];
    else if (i < 74) out[i] = p[i - 10];
    else if (i < 77) out[i] = groups[i - 74];
    else if (i < 80) out[i] = size[i - 77];
}

// Combines two independent 256-word DAG branches into a third slice.
kernel void batch_combine(device const uint *a [[buffer(0)]],
                          device const uint *b [[buffer(1)]],
                          device uint *out [[buffer(2)]],
                          uint i [[thread_position_in_grid]]) {
    if (i < 256) out[i] = a[i] ^ (b[i] * 3u + 7u);
}
