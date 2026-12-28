/* FIRE_LIVE_FASTKEY candidate detection, using caller output and count. */
#if defined(__aarch64__) && defined(__ARM_NEON) && !defined(__AARCH64EB__)
#include <arm_neon.h>
typedef unsigned char FastKeyVec __attribute__((vector_size(16)));
#define FASTKEY_SHIFT 2
static uint64_t fastkey_mask(FastKeyVec x) {
    // Comparison lanes are 0x00 or 0xff. On little-endian ARM each packed
    // nibble contributes its low bit to a sparse mask in source order.
    uint8x8_t packed = vshrn_n_u16(vreinterpretq_u16_u8(x), 4);
    return vget_lane_u64(vreinterpret_u64_u8(packed), 0) & UINT64_C(0x1111111111111111);
}
#elif defined(__SSE2__) && (defined(__clang__) || defined(__GNUC__))
#include <emmintrin.h>
typedef unsigned char FastKeyVec __attribute__((vector_size(16)));
#define FASTKEY_SHIFT 0
static uint64_t fastkey_mask(FastKeyVec x) {
    return (unsigned)_mm_movemask_epi8((__m128i)x);
}
#endif

static size_t neon_scan(const unsigned char *p,size_t n,uint32_t *fastkey_pos) {
    size_t start=0;
    size_t i = start, count = 0;
#ifdef FASTKEY_SHIFT
    FastKeyVec invalid = {0};
    for (; n - i > 16; i += 16) {
        FastKeyVec a, b;
        memcpy(&a, p + i, 16);
        memcpy(&b, p + i + 1, 16);
        invalid |= (FastKeyVec)(((a - 32) > 94) | (a == '"') | (a == '|') | (a == ';'));
        FastKeyVec possible = (FastKeyVec)((((a == 'v') | (a == 'f')) & ((b - '0') <= 9)) |
                                           ((a == 'i') & (b == 'o')) | ((a == 'l') & (b == 'i')));
        uint64_t lanes = fastkey_mask(possible);
        while (lanes) {
            fastkey_pos[count++] = (uint32_t)(i + (__builtin_ctzll(lanes) >> FASTKEY_SHIFT));
            lanes &= lanes - 1;
        }
    }
    if (fastkey_mask(invalid)) return SIZE_MAX;
#endif
    for (; i < n; ++i) {
        unsigned char a = p[i];
        if (a < 32 || a > 126 || a == '"' || a == '|' || a == ';') return SIZE_MAX;
        if (i + 1 == n) break;
        unsigned char b = p[i + 1];
        if (((a == 'v' || a == 'f') && b >= '0' && b <= '9') ||
            (a == 'i' && b == 'o') || (a == 'l' && b == 'i'))
            fastkey_pos[count++] = (uint32_t)i;
    }
    return count;
}
