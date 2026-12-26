// Thin Metal 4 fast buffer allocation & multi-op packed command tape executor.
#include "sys_metal_internal.h"

#include <string.h>

enum {
    FIRE_BATCH_DESC_BYTES = 256,
    FIRE_BATCH_OFFS_BYTE = 80,
    FIRE_BATCH_PARAMS_BYTE = 192,
    FIRE_BATCH_INLINE_PARAM_BYTES = 64,
    FIRE_BATCH_FLAG_BARRIER_PRE = 1u << 0,
    FIRE_BATCH_FLAG_BARRIER_POST = 1u << 1,
    FIRE_BATCH_FLAG_INDIRECT = 1u << 2,
    FIRE_BATCH_FLAG_PARAMS = 1u << 16,
    FIRE_BATCH_FLAG_SUPPRESS_BLIT_BARRIER = 1u << 20,
    FIRE_BATCH_EVENT_RECORD = 0u,
    FIRE_BATCH_EVENT_WAIT = 1u,
    FIRE_BATCH_EVENT_HOST_WAIT = 2u,
    FIRE_BATCH_EVENT_WAIT_ANE = 3u,
    FIRE_BATCH_GUARD_MAX = 5u
};

uint64_t fire_sys_metal_alloc_fast(uint64_t ctx, uint64_t bytes) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c) return 0;
            size_t len = bytes < 64 ? 64 : (size_t)bytes;
            id<MTLBuffer> buf = [c->device newBufferWithLength:len options:MTLResourceStorageModeShared];
            if (!buf) {
                fire_metal_set_errf("MTLBuffer allocFast failed (%llu bytes)", (unsigned long long)len);
                return 0;
            }
            return fire_metal_register_buffer(c, buf, len);
        }
    }
    return 0;
}

static inline void emit_barrier(FireMetalCtx *c, int force_blit_after) API_AVAILABLE(macos(26.0)) {
    MTLStages both = MTLStageDispatch | MTLStageBlit;
    MTLStages after = (c->has_blit || force_blit_after) ? both : MTLStageDispatch;
    [c->encoder barrierAfterEncoderStages:after beforeEncoderStages:both visibilityOptions:MTL4VisibilityOptionDevice];
    c->has_blit = 0;
    c->barriers++;
}

// As for Metal.barrier, a barrier on its own needs a command of the program before it.
static inline int has_program_work(const FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    return c->encoder && c->program_seq > c->seq;
}

static int exec_compute_cmd(FireMetalCtx *c, uint64_t ctx, const uint32_t w[20], const uint8_t *desc) API_AVAILABLE(macos(26.0)) {
    uint32_t pso_h = w[0], flags = w[1];
    uint32_t gx = w[2], gy = w[3], gz = w[4];
    uint32_t tx = w[5], ty = w[6], tz = w[7];
    int is_ind = (flags & FIRE_BATCH_FLAG_INDIRECT) != 0;

    if (!is_ind && gx == 0) {
        if (has_program_work(c) && (flags & (FIRE_BATCH_FLAG_BARRIER_PRE | FIRE_BATCH_FLAG_BARRIER_POST)))
            emit_barrier(c, 0);
        return 1;
    }
    if (pso_h == 0 || pso_h >= FIRE_METAL_MAX_PSOS || !c->psos[pso_h]) {
        fire_metal_set_err("execBatch invalid PSO handle");
        return 0;
    }
    if (is_ind) {
        if (tx == 0 || ty == 0 || tz == 0 || (gy & 3u) != 0 ||
            !fire_metal_get_buf_ctx(ctx, gx, gy, 12ull)) {
            fire_metal_set_err("execBatch invalid indirect dispatch arguments");
            return 0;
        }
    } else if (gy == 0 || gz == 0 || tx == 0 || ty == 0 || tz == 0) {
        if (has_program_work(c) && (flags & (FIRE_BATCH_FLAG_BARRIER_PRE | FIRE_BATCH_FLAG_BARRIER_POST)))
            emit_barrier(c, 0);
        return 1;
    }

    uint32_t buf_mask = (flags >> 3) & 0x7FFu;
    uint64_t offs[FIRE_METAL_BUF_SLOTS];
    if (buf_mask) {
        memcpy(offs, desc + FIRE_BATCH_OFFS_BYTE, sizeof(offs));
        for (uint32_t slot = 0; slot < FIRE_METAL_BUF_SLOTS; ++slot) {
            if (!(buf_mask & (1u << slot))) continue;
            if (!fire_metal_get_buf_ctx(ctx, w[8 + slot], offs[slot], 0)) {
                fire_metal_set_err("execBatch invalid buffer handle or offset");
                return 0;
            }
        }
    }

    int has_params = (flags & FIRE_BATCH_FLAG_PARAMS) != 0;
    if (has_params && !fire_metal_param_room(c, FIRE_METAL_PARAM_STRIDE)) return 0;
    if (!fire_metal_begin(c, FIRE_WORK_PROGRAM)) return 0;

    if (buf_mask) {
        for (uint32_t slot = 0; slot < FIRE_METAL_BUF_SLOTS; ++slot) {
            if (!(buf_mask & (1u << slot))) continue;
            uint64_t addr = c->buf_addrs[w[8 + slot]] + offs[slot];
            c->buf_shaded[w[8 + slot]] = 1;
            if (c->bound_is_accel[slot] || c->bound_addrs[slot] != addr) {
                c->bound_addrs[slot] = addr;
                c->bound_is_accel[slot] = 0;
                [c->arg_table setAddress:addr atIndex:(NSUInteger)slot];
            }
        }
    }

    if (flags & FIRE_BATCH_FLAG_BARRIER_PRE) {
        emit_barrier(c, 0);
    } else if (c->has_blit && !(flags & FIRE_BATCH_FLAG_SUPPRESS_BLIT_BARRIER)) {
        [c->encoder barrierAfterEncoderStages:MTLStageBlit
                          beforeEncoderStages:(MTLStageDispatch | MTLStageBlit)
                            visibilityOptions:MTL4VisibilityOptionDevice];
        c->has_blit = 0;
        c->barriers++;
    }

    fire_metal_stage_dispatch(c, pso_h, has_params ? (desc + FIRE_BATCH_PARAMS_BYTE) : NULL, FIRE_BATCH_INLINE_PARAM_BYTES);
    if (is_ind) {
        [c->encoder dispatchThreadgroupsWithIndirectBuffer:(MTLGPUAddress)(c->buf_addrs[gx] + (uint64_t)gy)
                                     threadsPerThreadgroup:MTLSizeMake((NSUInteger)tx, (NSUInteger)ty, (NSUInteger)tz)];
        c->indirect_dispatches++;
    } else {
        [c->encoder dispatchThreadgroups:MTLSizeMake((NSUInteger)gx, (NSUInteger)gy, (NSUInteger)gz)
                   threadsPerThreadgroup:MTLSizeMake((NSUInteger)tx, (NSUInteger)ty, (NSUInteger)tz)];
    }
    if (flags & FIRE_BATCH_FLAG_BARRIER_POST) emit_barrier(c, 0);
    return 1;
}

static int exec_blit_cmd(FireMetalCtx *c, uint64_t ctx, uint32_t op, const uint32_t w[20], const uint8_t *desc) API_AVAILABLE(macos(26.0)) {
    uint32_t flags = w[1];
    uint64_t offs[3];
    memcpy(offs, desc + FIRE_BATCH_OFFS_BYTE, sizeof(offs));
    uint64_t dst_h = w[8];
    uint64_t dst_off = offs[0];
    uint64_t bytes = (op == 1) ? offs[2] : offs[1];

    if (!fire_metal_get_buf_ctx(ctx, dst_h, dst_off, bytes) ||
        (op == 1 && !fire_metal_get_buf_ctx(ctx, w[9], offs[1], bytes))) {
        fire_metal_set_err(op == 1 ? "execBatch copyBuf invalid buffer or range"
                                   : "execBatch fillBuffer invalid buffer or range");
        return 0;
    }
    if (bytes == 0) {
        if (has_program_work(c) && (flags & (FIRE_BATCH_FLAG_BARRIER_PRE | FIRE_BATCH_FLAG_BARRIER_POST)))
            emit_barrier(c, 1);
        return 1;
    }
    if (!fire_metal_begin(c, FIRE_WORK_PROGRAM)) return 0;
    if (flags & FIRE_BATCH_FLAG_BARRIER_PRE) emit_barrier(c, 1);
    if (op == 1) {
        [c->encoder copyFromBuffer:c->bufs[w[9]] sourceOffset:(NSUInteger)offs[1]
                          toBuffer:c->bufs[dst_h] destinationOffset:(NSUInteger)dst_off size:(NSUInteger)bytes];
    } else {
        [c->encoder fillBuffer:c->bufs[dst_h] range:NSMakeRange((NSUInteger)dst_off, (NSUInteger)bytes)
                         value:(uint8_t)(w[2] & 0xFFu)];
    }
    c->has_blit = 1; c->buf_shaded[dst_h] = 1;
    if (flags & FIRE_BATCH_FLAG_BARRIER_POST) emit_barrier(c, 1);
    return 1;
}

static int exec_event_cmd(FireMetalCtx *c, const uint32_t w[20], const uint8_t *desc) API_AVAILABLE(macos(26.0)) {
    uint32_t subop = w[0], flags = w[1], slot = w[2];
    uint32_t extra = flags & ~(7u << 17);
    if (c->lost) {
        fire_metal_set_err("The GPU stopped responding, this Metal context is lost");
        return 0;
    }
    if (subop == FIRE_BATCH_EVENT_RECORD) {
        if ((extra & ~FIRE_BATCH_FLAG_BARRIER_POST) != 0) {
            fire_metal_set_err("execBatch invalid event flags");
            return 0;
        }
        if (slot >= FIRE_METAL_EVENTS) {
            fire_metal_set_err("execBatch event slot out of range");
            return 0;
        }
        if (!fire_metal_commit(c)) return 0;
        if (extra & FIRE_BATCH_FLAG_BARRIER_POST) c->ordered = 1;
        c->event_tokens[slot] = c->seq;
        c->event_valid[slot] = 1;
        return 1;
    }
    if (subop == FIRE_BATCH_EVENT_WAIT) {
        if ((extra & ~FIRE_BATCH_FLAG_BARRIER_POST) != 0) {
            fire_metal_set_err("execBatch invalid event flags");
            return 0;
        }
        if (slot >= FIRE_METAL_EVENTS) {
            fire_metal_set_err("execBatch event slot out of range");
            return 0;
        }
        if (!c->event_valid[slot]) {
            fire_metal_set_err("execBatch event slot not recorded");
            return 0;
        }
        if (c->active_slot >= 0 && !fire_metal_commit(c)) return 0;
        if (extra & FIRE_BATCH_FLAG_BARRIER_POST) c->ordered = 1;
        uint64_t tok = c->event_tokens[slot];
        if (tok > c->pending_wait_seq) c->pending_wait_seq = tok;
        return 1;
    }
    if (subop == FIRE_BATCH_EVENT_HOST_WAIT) {
        if (extra != 0) {
            fire_metal_set_err("execBatch invalid event flags");
            return 0;
        }
        if (slot >= FIRE_METAL_EVENTS) {
            fire_metal_set_err("execBatch event slot out of range");
            return 0;
        }
        if (!c->event_valid[slot]) {
            fire_metal_set_err("execBatch event slot not recorded");
            return 0;
        }
        uint64_t tok = c->event_tokens[slot];
        if (tok > 0 && !fire_metal_wait(c, tok)) return 0;
        return 1;
    }
    if (subop == FIRE_BATCH_EVENT_WAIT_ANE) {
        if ((extra & ~FIRE_BATCH_FLAG_BARRIER_POST) != 0) {
            fire_metal_set_err("execBatch invalid event flags");
            return 0;
        }
        if (!c->ane_wait_gpu) {
            fire_metal_set_err("execBatch aneWait requires initialized ANE");
            return 0;
        }
        uint64_t job_h = 0;
        memcpy(&job_h, desc + FIRE_BATCH_OFFS_BYTE, sizeof(job_h));
        return c->ane_wait_gpu(c, job_h, (extra & FIRE_BATCH_FLAG_BARRIER_POST) != 0);
    }
    fire_metal_set_err("execBatch invalid event subop");
    return 0;
}

static int exec_slice_guard_cmd(FireMetalCtx *c, uint64_t ctx, const uint32_t w[20], const uint8_t *desc) API_AVAILABLE(macos(26.0)) {
    uint32_t count = w[0], flags = w[1], write_mask = w[2];
    if (c->lost) {
        fire_metal_set_err("The GPU stopped responding, this Metal context is lost");
        return 0;
    }
    if ((flags & ~(7u << 17)) != 0) {
        fire_metal_set_err("execBatch sliceGuard invalid flags");
        return 0;
    }
    if (count == 0 || count > FIRE_BATCH_GUARD_MAX) {
        fire_metal_set_err("execBatch sliceGuard invalid count");
        return 0;
    }
    if ((write_mask & ~((1u << count) - 1u)) != 0) {
        fire_metal_set_err("execBatch sliceGuard invalid write mask");
        return 0;
    }
    uint64_t offs[FIRE_METAL_BUF_SLOTS];
    memcpy(offs, desc + FIRE_BATCH_OFFS_BYTE, sizeof(offs));
    for (uint32_t k = 0; k < count; ++k) {
        if (!fire_metal_get_buf_ctx(ctx, w[8 + k], offs[k], offs[FIRE_BATCH_GUARD_MAX + k])) {
            fire_metal_set_err("execBatch sliceGuard buffer or range out of bounds");
            return 0;
        }
    }
    for (uint32_t i = 0; i < count; ++i) {
        uint64_t li = offs[FIRE_BATCH_GUARD_MAX + i];
        if (li == 0) continue;
        uint64_t bi = offs[i];
        uint64_t ei = bi + li;
        uint32_t wi = (write_mask >> i) & 1u;
        for (uint32_t j = i + 1; j < count; ++j) {
            if (w[8 + i] != w[8 + j]) continue;
            uint32_t wj = (write_mask >> j) & 1u;
            if (!(wi | wj)) continue;
            uint64_t lj = offs[FIRE_BATCH_GUARD_MAX + j];
            if (lj == 0) continue;
            uint64_t bj = offs[j];
            uint64_t ej = bj + lj;
            if (bi < ej && bj < ei) {
                fire_metal_set_err("execBatch sliceGuard overlapping write slice");
                return 0;
            }
        }
    }
    return 1;
}

uint64_t fire_sys_metal_exec_batch(uint64_t ctx, uint64_t store_h, uint64_t byte_off, uint64_t cmd_count) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c) return 0;
        if ((byte_off & 7ull) != 0) {
            fire_metal_set_err("execBatch byte_off must be 8-byte aligned");
            return 0;
        }
        uint64_t slen = fire_sys_store_len(store_h);
        if (byte_off > slen || cmd_count > (slen - byte_off) / FIRE_BATCH_DESC_BYTES) {
            fire_metal_set_err("execBatch descriptor store range out of bounds");
            return 0;
        }
        if (cmd_count == 0) return 1;
        const uint8_t *base = (const uint8_t *)fire_sys_store_ptr(store_h, byte_off, cmd_count * FIRE_BATCH_DESC_BYTES, 0);

        for (uint64_t i = 0; i < cmd_count; ++i) {
            const uint8_t *desc = base + i * FIRE_BATCH_DESC_BYTES;
            uint32_t w[20];
            memcpy(w, desc, sizeof(w));
            uint32_t flags = w[1];
            uint32_t op = (flags >> 17) & 7u;

            if (op == 0) {
                if (!exec_compute_cmd(c, ctx, w, desc)) return 0;
            } else if (op == 1 || op == 2) {
                if (!exec_blit_cmd(c, ctx, op, w, desc)) return 0;
            } else if (op == 3) {
                if (!fire_metal_commit(c)) return 0;
                if (flags & FIRE_BATCH_FLAG_BARRIER_POST) c->ordered = 1;
            } else if (op == 4) {
                if (w[2] >= FIRE_METAL_TIMESTAMPS) {
                    fire_metal_set_err("execBatch writeTimestamp slot out of range");
                    return 0;
                }
                if ((flags & FIRE_BATCH_FLAG_BARRIER_PRE) && has_program_work(c)) emit_barrier(c, 0);
                if (!fire_metal_mark_timestamp(c, (unsigned)w[2])) return 0;
                if (flags & FIRE_BATCH_FLAG_BARRIER_POST) emit_barrier(c, 0);
            } else if (op == 5) {
                if (!exec_event_cmd(c, w, desc)) return 0;
            } else if (op == 6) {
                if (!exec_slice_guard_cmd(c, ctx, w, desc)) return 0;
            } else {
                fire_metal_set_errf("execBatch unknown op %u", op);
                return 0;
            }
        }
        return 1;
    }
    return 0;
}
