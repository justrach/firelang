// Thin IEEE-754 float32 libm / strtof / snprintf wrappers (f16Bits lives in pure Fire).
#include "sys_services.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static inline float f32_from_u64(uint64_t v) {
    uint32_t u = (uint32_t)v;
    float f = 0.0f;
    memcpy(&f, &u, 4);
    return f;
}

static inline uint64_t f32_to_u64(float f) {
    uint32_t u = 0;
    memcpy(&u, &f, 4);
    return (uint64_t)u;
}

uint64_t fire_sys_f32_rsqrt_bits(uint64_t u32_val) {
    return f32_to_u64(1.0f / sqrtf((float)(uint32_t)u32_val));
}

uint64_t fire_sys_f32_rsqrt_prod_bits(uint64_t a, uint64_t b) {
    return f32_to_u64(1.0f / sqrtf((float)(uint32_t)a * (float)(uint32_t)b));
}

uint64_t fire_sys_f32_parse_store_bits(uint64_t h, uint64_t off, uint64_t len) {
    char buf[128];
    if (!fire_sys_store_cstr(h, off, len, buf, sizeof(buf))) return 0;
    return f32_to_u64(strtof(buf, NULL));
}

uint64_t fire_sys_f32_add(uint64_t a, uint64_t b) { return f32_to_u64(f32_from_u64(a) + f32_from_u64(b)); }
uint64_t fire_sys_f32_sub(uint64_t a, uint64_t b) { return f32_to_u64(f32_from_u64(a) - f32_from_u64(b)); }
uint64_t fire_sys_f32_mul(uint64_t a, uint64_t b) { return f32_to_u64(f32_from_u64(a) * f32_from_u64(b)); }
uint64_t fire_sys_f32_div(uint64_t a, uint64_t b) { return f32_to_u64(f32_from_u64(a) / f32_from_u64(b)); }
uint64_t fire_sys_f32_sqrt(uint64_t a) { return f32_to_u64(sqrtf(f32_from_u64(a))); }
uint64_t fire_sys_f32_sin(uint64_t a) { return f32_to_u64(sinf(f32_from_u64(a))); }
uint64_t fire_sys_f32_cos(uint64_t a) { return f32_to_u64(cosf(f32_from_u64(a))); }
uint64_t fire_sys_f32_tan(uint64_t a) { return f32_to_u64(tanf(f32_from_u64(a))); }
uint64_t fire_sys_f32_atan2(uint64_t y, uint64_t x) { return f32_to_u64(atan2f(f32_from_u64(y), f32_from_u64(x))); }

uint64_t fire_sys_f32_acos(uint64_t a) {
    float v = f32_from_u64(a);
    if (v < -1.0f) v = -1.0f;
    if (v > 1.0f) v = 1.0f;
    return f32_to_u64(acosf(v));
}

uint64_t fire_sys_f32_pow(uint64_t a, uint64_t b) { return f32_to_u64(powf(f32_from_u64(a), f32_from_u64(b))); }
uint64_t fire_sys_f32_exp(uint64_t a) { return f32_to_u64(expf(f32_from_u64(a))); }
uint64_t fire_sys_f32_log(uint64_t a) { return f32_to_u64(logf(f32_from_u64(a))); }
uint64_t fire_sys_f32_floor(uint64_t a) { return f32_to_u64(floorf(f32_from_u64(a))); }
uint64_t fire_sys_f32_abs(uint64_t a) { return f32_to_u64(fabsf(f32_from_u64(a))); }
uint64_t fire_sys_f32_neg(uint64_t a) { return f32_to_u64(-f32_from_u64(a)); }

uint64_t fire_sys_f32_min(uint64_t a, uint64_t b) {
    float x = f32_from_u64(a), y = f32_from_u64(b);
    return f32_to_u64(x < y ? x : y);
}

uint64_t fire_sys_f32_max(uint64_t a, uint64_t b) {
    float x = f32_from_u64(a), y = f32_from_u64(b);
    return f32_to_u64(x > y ? x : y);
}

uint64_t fire_sys_f32_lt(uint64_t a, uint64_t b) { return (f32_from_u64(a) < f32_from_u64(b)) ? 1u : 0u; }
uint64_t fire_sys_f32_le(uint64_t a, uint64_t b) { return (f32_from_u64(a) <= f32_from_u64(b)) ? 1u : 0u; }
uint64_t fire_sys_f32_from_i64(uint64_t v) { return f32_to_u64((float)(int64_t)v); }
uint64_t fire_sys_f32_from_u64(uint64_t v) { return f32_to_u64((float)v); }

uint64_t fire_sys_f32_to_i64(uint64_t a) {
    float f = f32_from_u64(a);
    if (!isfinite(f)) return 0;
    if (f >= 9223372036854775808.0f) return (uint64_t)INT64_MAX;
    if (f < -9223372036854775808.0f) return (uint64_t)INT64_MIN;
    return (uint64_t)(int64_t)f;
}

uint64_t fire_sys_f32_to_u64(uint64_t a) {
    float f = f32_from_u64(a);
    if (!isfinite(f) || f <= 0.0f) return 0;
    if (f >= 18446744073709551616.0f) return UINT64_MAX;
    return (uint64_t)f;
}

uint64_t fire_sys_f32_format_store(uint64_t a) {
    char buf[64];
    float f = f32_from_u64(a);
    int n = 0;
    if (!isfinite(f) || fabsf(f) < 1e-12f) {
        buf[0] = '0';
        n = 1;
    } else {
        n = snprintf(buf, sizeof(buf), "%.7g", (double)f);
        if (n < 0) n = 0;
        if ((size_t)n >= sizeof(buf)) n = (int)sizeof(buf) - 1;
    }
    uint8_t *copy = calloc(1, n > 0 ? (size_t)n : 1);
    if (!copy) fire_sys_fatal("out of memory in Float.formatStore");
    if (n > 0) memcpy(copy, buf, (size_t)n);
    return fire_sys_store_register_owned(copy, (uint64_t)n);
}
