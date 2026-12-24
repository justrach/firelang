// Thin C11 ABI adapter delegating pure codec/conversion ops to checked Fire (`sys_codec.fire`).
#include "sys_services.h"
#include <stdlib.h>

typedef struct {
    uint64_t value;
    uint64_t ok;
} FireCodecResult;

typedef struct {
    const uint8_t *ptr;
    uint64_t len;
} FireCodecBytes;

typedef struct {
    uint8_t *ptr;
    uint64_t len;
} FireCodecMutBytes;

// Unused when a program only converts half floats.
static const uint8_t k_codec_empty[1] __attribute__((unused)) = {0};

#ifdef FIRE_SYS_CODEC_CRC32
extern FireCodecResult fire_codec_crc32(const FireCodecBytes *src);
uint64_t fire_sys_store_crc32(uint64_t h, uint64_t off, uint64_t len) {
    const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
    FireCodecBytes src = { len ? p : k_codec_empty, len };
    FireCodecResult r = fire_codec_crc32(&src);
    if (!r.ok) fire_sys_fatal("Store.crc32 failed");
    return r.value;
}
#endif

#ifdef FIRE_SYS_CODEC_ADLER32
extern FireCodecResult fire_codec_adler32(const FireCodecBytes *src);
uint64_t fire_sys_store_adler32(uint64_t h, uint64_t off, uint64_t len) {
    const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
    FireCodecBytes src = { len ? p : k_codec_empty, len };
    FireCodecResult r = fire_codec_adler32(&src);
    if (!r.ok) fire_sys_fatal("Store.adler32 failed");
    return r.value;
}
#endif

#ifdef FIRE_SYS_CODEC_BASE64
extern FireCodecResult fire_codec_base64(const FireCodecBytes *src, FireCodecMutBytes *dst);
uint64_t fire_sys_store_base64(uint64_t h, uint64_t off, uint64_t len) {
    const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
    if (len > (uint64_t)(SIZE_MAX / 4u) * 3u) fire_sys_fatal("Store.base64 size overflow");
    uint64_t out_len = ((len + 2u) / 3u) * 4u;
    uint8_t *out = (uint8_t *)calloc(1, out_len ? (size_t)out_len : 1u);
    if (!out) fire_sys_fatal("out of memory in Store.base64");
    FireCodecBytes src = { len ? p : k_codec_empty, len };
    FireCodecMutBytes dst = { out, out_len };
    FireCodecResult r = fire_codec_base64(&src, &dst);
    if (!r.ok) { free(out); fire_sys_fatal("Store.base64 failed"); }
    return fire_sys_store_register_owned(out, out_len);
}
#endif

#ifdef FIRE_SYS_CODEC_FNV1A64
extern FireCodecResult fire_codec_fnv1a64(const FireCodecBytes *src);
uint64_t fire_sys_store_fnv1a64(uint64_t h, uint64_t off, uint64_t len) {
    const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
    FireCodecBytes src = { len ? p : k_codec_empty, len };
    FireCodecResult r = fire_codec_fnv1a64(&src);
    if (!r.ok) fire_sys_fatal("Store.fnv1a64 failed");
    return r.value;
}
#endif

#ifdef FIRE_SYS_CODEC_F16
extern FireCodecResult fire_codec_f32_to_f16(uint64_t a);
uint64_t fire_sys_f32_to_f16_bits(uint64_t a) {
    FireCodecResult r = fire_codec_f32_to_f16(a);
    if (!r.ok) fire_sys_fatal("Float.f16Bits failed");
    return r.value;
}
#endif

#ifdef FIRE_SYS_CODEC_BF16
extern FireCodecResult fire_codec_f32_to_bf16(uint64_t a);
uint64_t fire_sys_f32_to_bf16_bits(uint64_t a) {
    FireCodecResult r = fire_codec_f32_to_bf16(a);
    if (!r.ok) fire_sys_fatal("F32.bf16Bits failed");
    return r.value;
}
#endif

#ifdef FIRE_SYS_CODEC_B64DEC
extern FireCodecResult fire_codec_base64_decode(const FireCodecBytes *src, FireCodecMutBytes *dst);
uint64_t fire_sys_store_base64_decode(uint64_t h, uint64_t off, uint64_t len) {
    const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
    if ((len % 4u) != 0) return 0;
    uint64_t out_cap = (len / 4u) * 3u;
    if (out_cap > (uint64_t)SIZE_MAX) return 0;
    uint8_t *out = (uint8_t *)calloc(1, out_cap ? (size_t)out_cap : 1u);
    if (!out) fire_sys_fatal("out of memory in Store.base64Decode");
    if (len == 0) return fire_sys_store_register_owned(out, 0);
    FireCodecBytes src = { p, len };
    FireCodecMutBytes dst = { out, out_cap };
    FireCodecResult r = fire_codec_base64_decode(&src, &dst);
    if (!r.ok || r.value == UINT64_MAX || r.value > out_cap) {
        free(out);
        return 0;
    }
    return fire_sys_store_register_owned(out, r.value);
}
#endif
