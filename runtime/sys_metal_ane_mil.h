#ifndef FIRE_SYS_METAL_ANE_MIL_H
#define FIRE_SYS_METAL_ANE_MIL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// "FANE" v1 binary descriptor (128-byte fixed header, little-endian) for
// Metal.aneLoad(ctx, specH, specOff, specLen):
//
// Offset  Size  Field
// ------  ----  -------------------------------------------------------------
//   0       4   magic          "FANE" (0x454E4146u)
//   4       4   version        1u (Probe B2 Static W8 1x1 conv SwiGLU FFN)
//   8       4   flags          bit 0 (1): CACHE_ONLY (return 0 quietly on miss)
//                              bit 1 (2): BLOCKWISE (iOS18 shift_scale vs affine)
//                              bit 2 (4): UNSCALED (no 1/8 input, 8x output factor)
//                              bit 3 (8): FORCE_RECOMPILE (rebuild cached model)
//                              bit 4 (16): PRELOAD_BATCH (parallel warm load of
//                                          reserved=n_keys u64 cache_keys appended
//                                          after cache_dir; returns preloaded count)
//                              bit 5 (32): COMPACT_SILU (gate-first tanh-SiLU +
//                                          2-block F split for F >= 4096 to avoid
//                                          ANE 32 MB SRAM cliff; when UNSCALED=0,
//                                          outputs y/8 directly for free GPU *8 join)
//                              bit 6 (64): VERIFY_ANE (inspect public CoreML
//                                          MLComputePlan on load; fail loudly if
//                                          any runtime op falls back off ANE or
//                                          if no conv op runs on ANE; does not
//                                          alter the .mlmodelc cache key)
//  12       4   H              hidden channels (input/output [1, H, 1, S] fp16)
//  16       4   F              FFN intermediate channels (F_ane)
//  20       4   S              sequence/chunk spatial width
//  24       4   cache_dir_len  UTF-8 length of cache_dir at offset 128 (0 = temp)
//  28       4   reserved       0
//  32       8   cache_key      u64 -> <cache_dir>/fane_<cache_key:016llx>.mlmodelc
//  40       4   wg_buf_h       Metal buf_h for W_gate int8 [F, H] (0 = inline)
//  44       4   sg_buf_h       Metal buf_h for S_gate fp16 [F]    (0 = inline)
//  48       4   wu_buf_h       Metal buf_h for W_up   int8 [F, H] (0 = inline)
//  52       4   su_buf_h       Metal buf_h for S_up   fp16 [F]    (0 = inline)
//  56       4   wd_buf_h       Metal buf_h for W_down int8 [H, F] (0 = inline)
//  60       4   sd_buf_h       Metal buf_h for S_down fp16 [H]    (0 = inline)
//  64       8   wg_off         byte offset in wg_buf_h (or relative to specOff)
//  72       8   sg_off         byte offset in sg_buf_h (or relative to specOff)
//  80       8   wu_off         byte offset in wu_buf_h (or relative to specOff)
//  88       8   su_off         byte offset in su_buf_h (or relative to specOff)
//  96       8   wd_off         byte offset in wd_buf_h (or relative to specOff)
// 104       8   sd_off         byte offset in sd_buf_h (or relative to specOff)
// 112      16   reserved2      0
// 128  cache_dir_len  UTF-8 cache directory path (optional inline weights after)
//
// 16-byte binding entry in Metal.aneSubmit(ctx, aneH, bindStore, bindOff, bindCount, waitGpu):
//   u32 buf_h      Metal buffer handle from Metal.aneAllocBuf
//   u32 is_output  0 = input feature, 1 = output feature
//   u64 slot_idx   0-based index into model's sorted input/output feature names
//                  (FANE Probe B2: input 0 = "x", output 0 = "y")

enum {
    FIRE_FANE_MAGIC = 0x454E4146u,
    FIRE_FANE_VERSION_SWIGLU_W8 = 1u,
    FIRE_FANE_HDR_BYTES = 128u,
    FIRE_FANE_FLAG_CACHE_ONLY = 1u << 0,
    FIRE_FANE_FLAG_BLOCKWISE = 1u << 1,
    FIRE_FANE_FLAG_UNSCALED = 1u << 2,
    FIRE_FANE_FLAG_FORCE_RECOMPILE = 1u << 3,
    FIRE_FANE_FLAG_PRELOAD_BATCH = 1u << 4,
    FIRE_FANE_FLAG_COMPACT_SILU = 1u << 5,
    FIRE_FANE_FLAG_VERIFY_ANE = 1u << 6,
    FIRE_ANE_BIND_BYTES = 16u
};

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t flags;
    uint32_t H;
    uint32_t F;
    uint32_t S;
    uint32_t cache_dir_len;
    uint32_t reserved;
    uint64_t cache_key;
    uint32_t wg_buf_h;
    uint32_t sg_buf_h;
    uint32_t wu_buf_h;
    uint32_t su_buf_h;
    uint32_t wd_buf_h;
    uint32_t sd_buf_h;
    uint64_t wg_off;
    uint64_t sg_off;
    uint64_t wu_off;
    uint64_t su_off;
    uint64_t wd_off;
    uint64_t sd_off;
    uint64_t reserved2[2];
} FireFaneHeader;

_Static_assert(sizeof(FireFaneHeader) == FIRE_FANE_HDR_BYTES, "FireFaneHeader must be 128B");

// Builds a CoreML MLProgram .mlpackage for Probe B2 Static W8 1x1 conv SwiGLU FFN.
// Uses pure C protobuf wire encoding + MILBlob v2 (zero external libs).
bool fire_ane_build_swiglu_w8_pkg(const char *pkg_dir,
                                  int64_t S, int64_t H, int64_t F,
                                  const void *wg_i8, const void *sg_f16,
                                  const void *wu_i8, const void *su_f16,
                                  const void *wd_i8, const void *sd_f16,
                                  bool use_blockwise, bool unscaled,
                                  bool compact_silu);

#endif
