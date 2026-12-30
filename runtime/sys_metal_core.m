// Thin Metal 3.2 / 4.0 / 4.1 device context, library/pipeline compilation, barriers & sync.
#include "sys_metal_internal.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static _Thread_local char g_metal_err[2048] = "ok";
static FireMetalCtx *g_ctxs[FIRE_METAL_MAX_CTXS] API_AVAILABLE(macos(26.0));

void fire_metal_set_err(const char *msg) {
    snprintf(g_metal_err, sizeof(g_metal_err), "%s", msg ? msg : "Metal error");
}

void fire_metal_set_errf(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt);
    vsnprintf(g_metal_err, sizeof(g_metal_err), fmt, ap);
    va_end(ap);
}

FireMetalCtx *fire_metal_get_ctx(uint64_t h) API_AVAILABLE(macos(26.0)) {
    if (h == 0 || h >= FIRE_METAL_MAX_CTXS) return NULL;
    FireMetalCtx *c = g_ctxs[h];
    return (c && c->used) ? c : NULL;
}

uint64_t fire_sys_metal_error_store(void) {
    size_t n = strlen(g_metal_err);
    uint8_t *copy = malloc(n ? n : 1);
    if (!copy) fire_sys_fatal("out of memory in Metal.errorStore");
    if (n > 0) memcpy(copy, g_metal_err, n);
    return fire_sys_store_register_owned(copy, (uint64_t)n);
}

uint64_t fire_sys_metal_open(void) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            int slot = 0;
            for (int i = 1; i < FIRE_METAL_MAX_CTXS; ++i) { if (!g_ctxs[i]) { slot = i; break; } }
            if (!slot) { fire_metal_set_err("Too many Metal contexts"); return 0; }
            FireMetalCtx *c = (FireMetalCtx *)calloc(1, sizeof(FireMetalCtx));
            if (!c) { fire_metal_set_err("OOM FireMetalCtx"); return 0; }
            c->used = 1; c->active_slot = -1;
            c->device = MTLCreateSystemDefaultDevice(); c->queue = c->device ? [c->device newMTL4CommandQueue] : nil;
            if (!c->device || !c->queue) { fire_metal_set_err(c->device ? "MTL4CommandQueue unsupported" : "No Metal device"); free(c); return 0; }
            NSError *err = nil;
            MTL4ArgumentTableDescriptor *atd = [[MTL4ArgumentTableDescriptor alloc] init];
            atd.maxBufferBindCount = 12; atd.maxTextureBindCount = FIRE_METAL_TEX_SLOTS; atd.initializeBindings = YES;
            c->arg_table = [c->device newArgumentTableWithDescriptor:atd error:&err];
            MTLResidencySetDescriptor *rsd = [[MTLResidencySetDescriptor alloc] init];
            rsd.initialCapacity = 256;
            if (c->arg_table) c->residency = [c->device newResidencySetWithDescriptor:rsd error:&err];
            c->event = (c->arg_table && c->residency) ? [c->device newSharedEvent] : nil;
            if (!c->event) { fire_metal_set_err(err ? err.localizedDescription.UTF8String : "Metal 4 resource setup failed"); free(c); return 0; }
            [c->residency requestResidency];
            [c->queue addResidencySet:c->residency];
            NSMutableArray<NSString *> *faults = c->faults = [NSMutableArray array];
            dispatch_group_t reports = c->reports = dispatch_group_create();
            c->on_report = ^(id<MTL4CommitFeedback> feedback) {
                if (feedback.error) @synchronized (faults) {
                    if (faults.count < 8) [faults addObject:feedback.error.localizedDescription ?: @"unknown error"];
                }
                dispatch_group_leave(reports);
            };
            for (size_t i = 0; i < FIRE_METAL_RING_SLOTS; ++i) {
                FireRingSlot *s = &c->slots[i];
                s->retired = [NSMutableArray array];
                s->allocator = [c->device newCommandAllocator]; s->cb = [c->device newCommandBuffer];
                s->params_buf = [c->device newBufferWithLength:FIRE_METAL_PARAM_BYTES options:MTLResourceStorageModeShared];
                if (!s->allocator || !s->cb || !s->params_buf) { fire_metal_set_err("Failed creating Metal 4 ring slot"); free(c); return 0; }
                s->params_ptr = (uint8_t *)s->params_buf.contents; s->params_gpu = s->params_buf.gpuAddress;
                [c->residency addAllocation:s->params_buf];
            }
            c->residency_dirty = 1; g_ctxs[slot] = c; return (uint64_t)slot;
        }
    }
    fire_metal_set_err("macOS 26.0+ required for Metal 4");
    return 0;
}

static int metal_msl41_enabled(void) {
    const char *env = getenv("FIRE_METAL_MSL40");
    if (env && strcmp(env, "1") == 0) return 0;
#if defined(__MAC_27_0)
    if (@available(macOS 27.0, *)) return 1;
#endif
    return 0;
}

static int metal_fast_math_enabled(void) {
    const char *env = getenv("FIRE_METAL_FAST_MATH");
    return (env && strcmp(env, "1") == 0) ? 1 : 0;
}

uint64_t fire_sys_metal_load_lib(uint64_t ctx, uint64_t path_h, uint64_t path_off, uint64_t path_len, uint64_t ver) {
    if (ver != 3 && ver != 4) fire_sys_fatal("Metal.loadLib version must be 3 or 4");
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            char path[4096];
            if (!fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path))) { fire_metal_set_err("Invalid Metal shader path"); return 0; }
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            int slot = 0;
            if (c) { for (int i = 1; i < FIRE_METAL_MAX_LIBS; ++i) { if (!c->libs[i]) { slot = i; break; } } }
            if (!c || !slot) { if (c) fire_metal_set_err("Lib table full"); return 0; }
            NSError *err = nil;
            NSString *nsPath = [NSString stringWithUTF8String:path];
            id<MTLLibrary> lib = nil;
            if (path_len >= 9 && memcmp(path + path_len - 9, ".metallib", 9) == 0) {
                lib = [c->device newLibraryWithURL:[NSURL fileURLWithPath:nsPath] error:&err];
                if (!lib) { fire_metal_set_errf("Metal metallib failed (%s): %s", path, err.localizedDescription.UTF8String ?: "load error"); return 0; }
            } else {
                NSString *src = [NSString stringWithContentsOfFile:nsPath encoding:NSUTF8StringEncoding error:&err];
                if (!src) { fire_metal_set_errf("Failed reading %s: %s", path, err.localizedDescription.UTF8String ?: "read error"); return 0; }
                src = fire_metal_expand_includes(nsPath, src);
                if (!src) return 0;
                MTLCompileOptions *opts = [[MTLCompileOptions alloc] init];
                if (ver == 4) {
                    opts.languageVersion = MTLLanguageVersion4_0;
#if defined(__MAC_27_0)
                    if (@available(macOS 27.0, *)) {
                        if (metal_msl41_enabled()) opts.languageVersion = MTLLanguageVersion4_1;
                    }
#endif
                } else {
                    opts.languageVersion = MTLLanguageVersion3_2;
                }
                opts.mathMode = metal_fast_math_enabled() ? MTLMathModeRelaxed : MTLMathModeSafe;
                lib = [c->device newLibraryWithSource:src options:opts error:&err];
                if (!lib) { fire_metal_set_errf("Metal compile failed (%s): %s", path, err.localizedDescription.UTF8String ?: "compile error"); return 0; }
            }
            c->libs[slot] = lib; c->lib_is_m4[slot] = (ver == 4);
            return (uint64_t)slot;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_pipeline(uint64_t ctx, uint64_t lib_h, uint64_t name_h, uint64_t name_off, uint64_t name_len) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            char name[512];
            if (!fire_sys_store_cstr(name_h, name_off, name_len, name, sizeof(name))) { fire_metal_set_err("Invalid Metal kernel name"); return 0; }
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || lib_h == 0 || lib_h >= FIRE_METAL_MAX_LIBS || !c->libs[lib_h]) return 0;
            int slot = 0;
            for (int i = 1; i < FIRE_METAL_MAX_PSOS; ++i) { if (!c->psos[i]) { slot = i; break; } }
            if (!slot) { fire_metal_set_err("PSO table full"); return 0; }
            NSError *err = nil;
            id<MTLFunction> fn = [c->libs[lib_h] newFunctionWithName:[NSString stringWithUTF8String:name]];
            id<MTLComputePipelineState> pso = fn ? [c->device newComputePipelineStateWithFunction:fn error:&err] : nil;
            if (!pso) { fire_metal_set_errf(fn ? "PSO failed (%s): %s" : "Missing Metal kernel: %s", name, err.localizedDescription.UTF8String ?: "error"); return 0; }
            c->psos[slot] = pso; c->pso_is_m4[slot] = c->lib_is_m4[lib_h]; return (uint64_t)slot;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_barrier(uint64_t ctx) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c) return 0;
        if (c->encoder && c->program_seq > c->seq) {
            MTLStages st = MTLStageDispatch | MTLStageBlit;
            [c->encoder barrierAfterEncoderStages:(c->has_blit ? st : MTLStageDispatch) beforeEncoderStages:st visibilityOptions:MTL4VisibilityOptionDevice];
            c->has_blit = 0;
            c->barriers++;
        }
        return 1;
    }
    return 0;
}

uint64_t fire_sys_metal_sync(uint64_t ctx) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        return c && fire_metal_settle(c) && !fire_metal_failed(c, 1);
    }
    return 0;
}

// One heap per context. Never reuse or resolve a slot while GPU writes are in
// flight, including across automatic command-buffer commits from ring rollover.
uint64_t fire_metal_mark_timestamp(FireMetalCtx *c, unsigned index) API_AVAILABLE(macos(26.0)) {
    if (index >= FIRE_METAL_TIMESTAMPS) {
        fire_metal_set_err("Timestamp slot out of range");
        return 0;
    }
    @autoreleasepool {
        uint64_t bit = UINT64_C(1) << index;
        if (c->pending_timestamps & bit) {
            fire_metal_set_err("Timestamp slot already pending; call Metal.sync before reuse");
            return 0;
        }
        if (!c->timestamps) {
            c->timestamp_hz = [c->device queryTimestampFrequency];
            if (!c->timestamp_hz) {
                fire_metal_set_err("GPU timestamp frequency unavailable");
                return 0;
            }
            MTL4CounterHeapDescriptor *desc = [[MTL4CounterHeapDescriptor alloc] init];
            desc.type = MTL4CounterHeapTypeTimestamp;
            desc.count = FIRE_METAL_TIMESTAMPS;
            NSError *err = nil;
            c->timestamps = [c->device newCounterHeapWithDescriptor:desc error:&err];
            if (!c->timestamps) {
                fire_metal_set_err(err.localizedDescription.UTF8String ?: "Cannot create timestamp heap");
                return 0;
            }
        }
        if (!fire_metal_begin(c, FIRE_WORK_PROGRAM)) return 0;
        if (!c->pending_timestamps) {
            [c->timestamps invalidateCounterRange:NSMakeRange(0, FIRE_METAL_TIMESTAMPS)];
            c->completed_timestamps = 0;
        }
        [c->encoder writeTimestampWithGranularity:MTL4TimestampGranularityPrecise
                                         intoHeap:c->timestamps atIndex:index];
        c->pending_timestamps |= bit;
        return 1;
    }
}

static uint64_t timestamp_ns(FireMetalCtx *c, unsigned index) API_AVAILABLE(macos(26.0)) {
    if (!(c->completed_timestamps & (UINT64_C(1) << index))) return 0;
    @autoreleasepool {
        NSData *data = [c->timestamps resolveCounterRange:NSMakeRange(index, 1)];
        MTL4TimestampHeapEntry entry;
        if (data.length != sizeof(entry)) {
            fire_metal_set_err("Cannot resolve timestamp");
            return 0;
        }
        memcpy(&entry, data.bytes, sizeof(entry));
        __uint128_t ns = (__uint128_t)entry.timestamp * 1000000000 / c->timestamp_hz;
        return ns <= UINT64_MAX ? (uint64_t)ns : 0;
    }
}

uint64_t fire_sys_metal_stat(uint64_t ctx, uint64_t which) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c) return 0;
        if (which == 0) return c->m3_dispatches;
        if (which == 1) return c->m4_dispatches;
        if (which == 2) return c->barriers;
        if (which == 3) return c->commits;
        if (which == 4) return c->total_vram_bytes;
        if (which == 5) return (uint64_t)c->device.maxBufferLength;
        if (which == 6) return (uint64_t)fire_metal_commit(c);
        if (which == 7) return fire_metal_finished(c) >= c->seq ? 1u : 0u;
        if (which == 8) return c->indirect_dispatches;
        if (which >= 64 && which < 128) return fire_metal_mark_timestamp(c, (unsigned)which - 64);
        if (which >= 128 && which < 192) return timestamp_ns(c, (unsigned)which - 128);
    }
    return 0;
}

uint64_t fire_sys_metal_info(uint64_t ctx, uint64_t which) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c) return 0;
        if (which == 0) {
#if defined(__MAC_27_0)
            if ([c->device supportsFamily:MTLGPUFamilyApple11]) return 11;
#endif
            static const MTLGPUFamily fams[] = { MTLGPUFamilyApple10, MTLGPUFamilyApple9, MTLGPUFamilyApple8, MTLGPUFamilyApple7, MTLGPUFamilyApple6 };
            static const uint64_t ids[] = { 10, 9, 8, 7, 6 };
            for (size_t i = 0; i < 5; ++i) if ([c->device supportsFamily:fams[i]]) return ids[i];
            return 0;
        }
        if (which == 1) return c->device.supportsRaytracing ? 1u : 0u;
        if (which == 2) return [c->device supportsFamily:MTLGPUFamilyApple7] ? 1u : 0u;
        if (which == 3) return (uint64_t)c->device.recommendedMaxWorkingSetSize;
        if (which == 4) return c->device.hasUnifiedMemory ? 1u : 0u;
        if (which == 5) return (uint64_t)c->device.currentAllocatedSize;
        if (which == 6) return (uint64_t)c->device.maxThreadsPerThreadgroup.width;
        if (which == 7) return (metal_msl41_enabled() && [c->device supportsFamily:MTLGPUFamilyApple10]) ? 1u : 0u;
    } return 0;
}

uint64_t fire_sys_metal_device_name_store(uint64_t ctx) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            const char *name = (c && c->device && c->device.name) ? c->device.name.UTF8String : "Unknown Metal GPU";
            size_t n = name ? strlen(name) : 0;
            uint8_t *copy = (uint8_t *)calloc(1, n ? n : 1u);
            if (!copy) fire_sys_fatal("out of memory in Metal.deviceNameStore");
            if (n > 0) memcpy(copy, name, n);
            return fire_sys_store_register_owned(copy, (uint64_t)n);
        }
    } return 0;
}

uint64_t fire_sys_metal_close(uint64_t ctx) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c) return 0;
            // A lost GPU may still be using everything, so nothing is released.
            if (!fire_metal_settle(c) || dispatch_group_wait(c->reports, dispatch_time(DISPATCH_TIME_NOW, FIRE_METAL_REPORT_NS))) {
                c->used = 0; g_ctxs[ctx] = NULL;
                return 0;
            }
            if (c->residency) { [c->queue removeResidencySet:c->residency]; [c->residency removeAllAllocations]; [c->residency commit]; [c->residency endResidency]; }
            for (int i = 0; i < FIRE_METAL_MAX_ACCELS; ++i) { c->accels[i] = nil; c->updatable[i].own = nil; }
            for (int i = 0; i < FIRE_METAL_MAX_TEXS; ++i) c->texs[i] = nil;
            for (int i = 0; i < FIRE_METAL_MAX_BUFS; ++i) c->bufs[i] = nil;
            if (c->ane_cleanup) { c->ane_cleanup(c->ane_state, 0); c->ane_state = NULL; c->ane_cleanup = NULL; c->ane_wait_gpu = NULL; }
            for (int i = 0; i < FIRE_METAL_MAX_PSOS; ++i) c->psos[i] = nil;
            for (int i = 0; i < FIRE_METAL_MAX_LIBS; ++i) c->libs[i] = nil;
            for (size_t i = 0; i < FIRE_METAL_RING_SLOTS; ++i) {
                FireRingSlot *s = &c->slots[i];
                s->allocator = nil; s->cb = nil; s->params_buf = nil; s->retired = nil;
            }
            for (size_t i = 0; i < FIRE_METAL_SCRATCHES; ++i) c->scratch[i] = nil;
            c->timestamps = nil; c->loose_sizes = nil; c->update_scratch = nil; c->gather = nil; c->gather_table = nil; c->on_report = nil; c->faults = nil; c->reports = nil;
            c->last_pso = nil; c->event = nil; c->residency = nil; c->arg_table = nil; c->queue = nil; c->device = nil;
            c->used = 0; g_ctxs[ctx] = NULL; free(c);
            return 0;
        }
    } return 0;
}
