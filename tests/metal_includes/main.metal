// Loaded by tests/metal_includes.fire, which checks what the kernel returns.
#include <metal_stdlib>
#include "lib/shapes.metal"
#include "common.metal" // Again, but it says #pragma once.
using namespace metal;

// Without #pragma once a file goes in every time.
#define NAME twice
#define FACTOR 2.0f
#include "scale.metal"
#undef NAME
#undef FACTOR
#define NAME thrice
#define FACTOR 3.0f
#include "scale.metal"

// The compiler skips the first of these, so the second has to count.
#if 0
#include "late.metal"
#endif
#include "late.metal"

/* Not an include:
#include "square.metal"
*/
static_assert(__LINE__ == 26, "an include must not change the line numbers");

kernel void includes(device float *out [[buffer(0)]]) {
    out[0] = area(3.0f);
    out[1] = twice(offset);
    out[2] = thrice(offset);
    out[3] = late();
}
