// Thin Metal hardware raytracing BLAS/TLAS acceleration structure shim.
#include "sys_metal_internal.h"

#include <string.h>

// ---- Acceleration structures ----
//
// Builds are recorded, not awaited. Those in one command buffer run at the same
// time, so each has its own structure and its own range of scratch memory.
// fire_metal_begin orders them after the commands that write their inputs and
// before everything that reads their results. A program with large structures
// waits once, at the first use of one, to replace them all by compacted copies.

static int valid_accel(FireMetalCtx *c, uint64_t h) API_AVAILABLE(macos(26.0)) {
    return h != 0 && h < FIRE_METAL_MAX_ACCELS && c->accels[h];
}

int fire_metal_free_accel_slot(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    for (int i = 1; i < FIRE_METAL_MAX_ACCELS; ++i) if (!c->accels[i]) return i;
    fire_metal_set_err("Metal accel table full");
    return 0;
}

static id<MTLBuffer> new_tracked_buffer(FireMetalCtx *c, size_t len, MTLResourceOptions options) API_AVAILABLE(macos(26.0)) {
    id<MTLBuffer> buf = [c->device newBufferWithLength:len options:options];
    if (buf) fire_metal_track(c, buf);
    return buf;
}

// Scratch for one build, in the command buffer being recorded. Its builds never
// share a range. When there is no room left, submit and continue in the next one.
// Command buffers use a few scratch buffers in turn, whatever the ring size, and
// one starts over only after the command buffer that used it last has finished.
// Updates share one range instead. No two of them run at the same time, because
// each waits for all earlier runtime work. The range stays allocated, since a
// program that rebuilds a mesh in every frame needs it again right away.
MTL4BufferRange fire_metal_take_scratch(FireMetalCtx *c, size_t need, int update) API_AVAILABLE(macos(26.0)) {
    const MTL4BufferRange none = MTL4BufferRangeMake(0, 0);
    need = need < 256 ? 256 : (need + 255) & ~(size_t)255;
    size_t used = c->active_slot >= 0 ? c->slots[c->active_slot].scratch_sum : 0;
    if (need > FIRE_METAL_SCRATCH_BYTES && !update) {
        // Too big to share. Wait, so that only one such range exists at a time.
        if (!fire_metal_wait(c, fire_metal_newest(c)) || !fire_metal_ensure_encoder(c)) return none;
        id<MTLBuffer> own = new_tracked_buffer(c, need, MTLResourceStorageModePrivate);
        if (!own) return none;
        fire_metal_retire(c, own);
        c->slots[c->active_slot].scratch_sum = need;
        return MTL4BufferRangeMake(own.gpuAddress, need);
    }
    if (used && used + need > FIRE_METAL_SCRATCH_BYTES && !fire_metal_commit(c)) return none;
    if (!fire_metal_ensure_encoder(c)) return none;
    FireRingSlot *s = &c->slots[c->active_slot];
    if (update) {
        if (need > c->update_scratch.length) {
            id<MTLBuffer> bigger = new_tracked_buffer(c, need, MTLResourceStorageModePrivate);
            if (!bigger) return none;
            if (c->update_scratch) fire_metal_retire(c, c->update_scratch);
            c->update_scratch = bigger;
        }
        s->scratch_sum += need;
        return MTL4BufferRangeMake(c->update_scratch.gpuAddress, need);
    }
    const uint64_t now = fire_metal_newest(c), last = now > FIRE_METAL_SCRATCHES ? now - FIRE_METAL_SCRATCHES : 0;
    if (!fire_metal_wait(c, last)) return none;
    id<MTLBuffer> scratch = c->scratch[now % FIRE_METAL_SCRATCHES];
    if (s->scratch_off + need > scratch.length) {
        size_t len = FIRE_METAL_SCRATCH_MIN;
        while (len < need || (len <= scratch.length && len < FIRE_METAL_SCRATCH_BYTES)) len *= 2;
        id<MTLBuffer> bigger = new_tracked_buffer(c, len, MTLResourceStorageModePrivate);
        if (!bigger) return none;
        if (scratch) fire_metal_retire(c, scratch);
        c->scratch[now % FIRE_METAL_SCRATCHES] = scratch = bigger; s->scratch_off = 0;
    }
    MTL4BufferRange range = MTL4BufferRangeMake(scratch.gpuAddress + s->scratch_off, need);
    s->scratch_off += need; s->scratch_sum += need;
    return range;
}

static size_t find_loose(const FireMetalCtx *c, uint64_t h) API_AVAILABLE(macos(26.0)) {
    size_t i = 0;
    while (i < c->loose_count && c->loose[i] != h) ++i;
    return i;
}

// Decide what becomes of all loose structures: a few stay as they are, more are
// replaced by compacted copies. A copy has a new resource id, so this runs
// before a program or another structure gets to see one.
int fire_metal_settle_accels(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    size_t n = c->loose_count;
    if (!n) return 1;
    if (c->kept_bytes + c->loose_bytes <= FIRE_METAL_KEEP_BYTES) {
        for (size_t i = 0; i < n; ++i) c->accel_kept[c->loose[i]] = 1;
        c->kept_bytes += c->loose_bytes;
        c->loose_count = c->loose_bytes = 0;
        return 1;
    }
    if (!c->loose_sizes) c->loose_sizes = new_tracked_buffer(c, FIRE_METAL_MAX_ACCELS * 8, MTLResourceStorageModeShared);
    if (!c->loose_sizes) { fire_metal_set_err("Failed allocating BLAS sizes"); return 0; }
    uint64_t *sizes = (uint64_t *)c->loose_sizes.contents;
    memset(sizes, 0, n * 8);
    if (!fire_metal_begin(c, FIRE_WORK_AFTER_BUILD)) return 0;
    for (size_t i = 0; i < n; ++i)
        [c->encoder writeCompactedAccelerationStructureSize:c->accels[c->loose[i]]
                                                   toBuffer:MTL4BufferRangeMake(c->loose_sizes.gpuAddress + i * 8, 8)];
    if (!fire_metal_wait(c, fire_metal_newest(c))) return 0;

    int built_all = !fire_metal_failed(c, 0);
    for (size_t i = 0; built_all && i < n; ++i) {
        built_all = sizes[i] != 0 && sizes[i] <= c->accels[c->loose[i]].size;
        if (!built_all) fire_metal_set_err("BLAS build failed");
    }
    if (!built_all) {
        // Take the handles back. The GPU must never read an unfinished structure.
        for (size_t i = 0; i < n; ++i) { fire_metal_retire(c, c->accels[c->loose[i]]); c->accels[c->loose[i]] = nil; }
        c->loose_count = c->loose_bytes = 0;
        return 0;
    }
    if (!fire_metal_begin(c, FIRE_WORK_AFTER_BUILD)) return 0;
    for (size_t i = 0; i < n; ++i) {
        id<MTLAccelerationStructure> built = c->accels[c->loose[i]];
        id<MTLAccelerationStructure> compact = [c->device newAccelerationStructureWithSize:(NSUInteger)sizes[i]];
        if (!compact) continue; // The built structure works too, it is only larger.
        [c->encoder copyAndCompactAccelerationStructure:built toAccelerationStructure:compact];
        fire_metal_track(c, compact);
        fire_metal_retire(c, built);
        c->accels[c->loose[i]] = compact;
    }
    c->loose_count = c->loose_bytes = 0;
    return 1;
}

// Metal reads vertices at whatever address an index leads to. Check the indices
// while the CPU can see them: not in private memory, and not while commands
// that may write them are still outstanding.
static int indices_fit(FireMetalCtx *c, uint64_t vert_buf, uint64_t stride, uint64_t idx_buf, uint64_t count) API_AVAILABLE(macos(26.0)) {
    if (c->buf_private[idx_buf] || (c->buf_shaded[idx_buf] && c->program_seq > fire_metal_finished(c))) return 1;
    const uint32_t *indices = (const uint32_t *)c->bufs[idx_buf].contents;
    uint32_t last = 0;
    for (uint64_t i = 0; i < count; ++i) last = indices[i] > last ? indices[i] : last;
    return last <= (c->buf_lens[vert_buf] - 12) / stride;
}

uint64_t fire_sys_metal_accel_build_triangles(uint64_t ctx, uint64_t vert_buf, uint64_t vert_stride, uint64_t idx_buf, uint64_t tri_count) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || !c->device.supportsRaytracing) { fire_metal_set_err("Raytracing unsupported"); return 0; }
            if (vert_buf == 0 || vert_buf >= FIRE_METAL_MAX_BUFS || !c->bufs[vert_buf]) return 0;
            if (idx_buf == 0 || idx_buf >= FIRE_METAL_MAX_BUFS || !c->bufs[idx_buf]) return 0;
            if (vert_stride < 12 || vert_stride % 4 != 0 || tri_count == 0 || tri_count > 100000000ull) {
                fire_metal_set_err("Vertex stride must be a multiple of 4 from 12, triangle count 1 to 100000000");
                return 0;
            }
            if (c->buf_lens[vert_buf] < vert_stride || c->buf_lens[idx_buf] < tri_count * 12ull) {
                fire_metal_set_err("Triangle geometry buffer smaller than stride/count");
                return 0;
            }
            if (!indices_fit(c, vert_buf, vert_stride, idx_buf, tri_count * 3)) {
                fire_metal_set_err("Triangle index outside the vertex buffer");
                return 0;
            }
            int slot = fire_metal_free_accel_slot(c);
            if (!slot) return 0;

            MTL4AccelerationStructureTriangleGeometryDescriptor *geom = [MTL4AccelerationStructureTriangleGeometryDescriptor new];
            geom.vertexBuffer = MTL4BufferRangeMake(c->buf_addrs[vert_buf], c->buf_lens[vert_buf]);
            geom.vertexStride = (NSUInteger)vert_stride;
            geom.vertexFormat = MTLAttributeFormatFloat3;
            geom.indexBuffer = MTL4BufferRangeMake(c->buf_addrs[idx_buf], tri_count * 12);
            geom.indexType = MTLIndexTypeUInt32;
            geom.triangleCount = (NSUInteger)tri_count;
            geom.opaque = YES;
            MTL4PrimitiveAccelerationStructureDescriptor *prim = [MTL4PrimitiveAccelerationStructureDescriptor new];
            prim.geometryDescriptors = @[geom];

            MTLAccelerationStructureSizes sizes = [c->device accelerationStructureSizesWithDescriptor:prim];
            if (c->loose_bytes + sizes.accelerationStructureSize > FIRE_METAL_LOOSE_BYTES && !fire_metal_settle_accels(c)) return 0;
            id<MTLAccelerationStructure> built = [c->device newAccelerationStructureWithSize:sizes.accelerationStructureSize];
            MTL4BufferRange scratch = built ? fire_metal_take_scratch(c, sizes.buildScratchBufferSize, 0) : MTL4BufferRangeMake(0, 0);
            if (!scratch.bufferAddress) { if (!c->lost) fire_metal_set_err("Failed allocating BLAS buffers"); return 0; }
            if (!fire_metal_begin(c, FIRE_WORK_BUILD)) return 0;
            [c->encoder buildAccelerationStructure:built descriptor:prim scratchBuffer:scratch];
            fire_metal_track(c, built);
            c->accels[slot] = built;
            c->loose[c->loose_count++] = (uint16_t)slot;
            c->loose_bytes += built.size;
            c->buf_reads[vert_buf] = c->buf_reads[idx_buf] = fire_metal_newest(c);
            // Give an idle GPU these builds now, while the program goes on with the next ones.
            if (c->slots[c->active_slot].scratch_sum >= FIRE_METAL_SCRATCH_SUBMIT && c->event.signaledValue >= c->seq && !fire_metal_commit(c)) return 0;
            // The program may close a file mapping as soon as this returns.
            if ((c->buf_mapped[vert_buf] || c->buf_mapped[idx_buf]) && !fire_metal_wait(c, fire_metal_newest(c))) return 0;
            return (uint64_t)slot;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_accel_build_instances(uint64_t ctx, uint64_t inst_buf, uint64_t inst_count, uint64_t blas_store, uint64_t blas_count) {
    typedef MTLAccelerationStructureInstanceDescriptor Given;
    if (@available(macOS 26.0, *)) {
        typedef MTLIndirectAccelerationStructureInstanceDescriptor Placed;
        _Static_assert(offsetof(Given, accelerationStructureIndex) == 60 && offsetof(Placed, userID) == 60, "same first 60 bytes");
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || !c->device.supportsRaytracing) { fire_metal_set_err("Raytracing unsupported"); return 0; }
            if (inst_buf == 0 || inst_buf >= FIRE_METAL_MAX_BUFS || !c->bufs[inst_buf]) return 0;
            if (inst_count == 0 || blas_count == 0 || inst_count > 1000000ull || blas_count > FIRE_METAL_MAX_ACCELS) return 0;
            if (c->buf_private[inst_buf]) { fire_metal_set_err("CPU access on private Metal buffer"); return 0; }
            if (c->buf_lens[inst_buf] < inst_count * sizeof(Given)) {
                fire_metal_set_err("Instance descriptor buffer too small");
                return 0;
            }
            const uint64_t *blas_handles = (const uint64_t *)fire_sys_store_ptr(blas_store, 0, blas_count * 8ull, 0);
            for (uint64_t i = 0; i < blas_count; ++i) {
                if (!valid_accel(c, blas_handles[i])) {
                    fire_metal_set_err("Invalid BLAS handle in accelBuildInstances");
                    return 0;
                }
            }
            int slot = fire_metal_free_accel_slot(c);
            if (!slot || !fire_metal_settle_accels(c)) return 0;
            // The CPU reads the descriptors here, so commands that may write them have to finish.
            if (c->buf_shaded[inst_buf] && !fire_metal_wait(c, c->program_seq)) return 0;

            MTLResourceID ids[FIRE_METAL_MAX_ACCELS];
            for (uint64_t i = 0; i < blas_count; ++i) ids[i] = c->accels[blas_handles[i]].gpuResourceID;
            id<MTLBuffer> list = [c->device newBufferWithLength:(NSUInteger)(inst_count * sizeof(Placed)) options:MTLResourceStorageModeShared];
            if (!list) { fire_metal_set_err("Failed allocating TLAS buffers"); return 0; }
            const Given *given = (const Given *)c->bufs[inst_buf].contents;
            Placed *placed = (Placed *)list.contents;
            for (uint64_t i = 0; i < inst_count; ++i) {
                uint32_t index = given[i].accelerationStructureIndex;
                if (index >= blas_count) {
                    fire_metal_set_err("Instance accelerationStructureIndex out of bounds");
                    return 0;
                }
                memcpy(&placed[i], &given[i], 60);
                placed[i].userID = 0;
                placed[i].accelerationStructureID = ids[index];
            }

            MTL4InstanceAccelerationStructureDescriptor *desc = [MTL4InstanceAccelerationStructureDescriptor new];
            desc.instanceCount = (NSUInteger)inst_count;
            desc.instanceDescriptorBuffer = MTL4BufferRangeMake(list.gpuAddress, inst_count * sizeof(Placed));
            desc.instanceDescriptorStride = sizeof(Placed);
            desc.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeIndirect;

            MTLAccelerationStructureSizes sizes = [c->device accelerationStructureSizesWithDescriptor:desc];
            id<MTLAccelerationStructure> tlas = [c->device newAccelerationStructureWithSize:sizes.accelerationStructureSize];
            MTL4BufferRange scratch = tlas ? fire_metal_take_scratch(c, sizes.buildScratchBufferSize, 0) : MTL4BufferRangeMake(0, 0);
            if (!scratch.bufferAddress) { if (!c->lost) fire_metal_set_err("Failed allocating TLAS buffers"); return 0; }
            if (!fire_metal_begin(c, FIRE_WORK_AFTER_BUILD)) return 0;
            [c->encoder buildAccelerationStructure:tlas descriptor:desc scratchBuffer:scratch];
            fire_metal_track(c, list);
            fire_metal_retire(c, list);
            fire_metal_track(c, tlas);
            c->accels[slot] = tlas;
            return (uint64_t)slot;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_set_accel(uint64_t ctx, uint64_t slot, uint64_t accel_h) {
    if (slot >= FIRE_METAL_BUF_SLOTS) fire_sys_fatal("Metal accel slot >= 11");
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || !valid_accel(c, accel_h)) return 0;
            if (find_loose(c, accel_h) < c->loose_count && !fire_metal_settle_accels(c)) return 0;
            MTLResourceID rid = c->accels[accel_h].gpuResourceID;
            if (!c->bound_is_accel[slot] || c->bound_addrs[slot] != rid._impl) {
                c->bound_addrs[slot] = rid._impl;
                c->bound_is_accel[slot] = 1;
                [c->arg_table setResource:rid atBufferIndex:(NSUInteger)slot];
            }
            return 1;
        }
    }
    return 0;
}

// The id a shader reads as an acceleration structure from any buffer. The
// program keeps it until Metal.accelFree, so it has to be the final one.
uint64_t fire_sys_metal_accel_id(uint64_t ctx, uint64_t accel_h) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || !valid_accel(c, accel_h)) return 0;
            if (find_loose(c, accel_h) < c->loose_count && !fire_metal_settle_accels(c)) return 0;
            return c->accels[accel_h].gpuResourceID._impl;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_accel_free(uint64_t ctx, uint64_t accel_h) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || !valid_accel(c, accel_h)) return 0;
            for (int i = 0; i < FIRE_METAL_MAX_ACCELS; ++i) {
                if (c->updatable[i].holds[accel_h / 64] >> (accel_h % 64) & 1) { fire_metal_set_err("Acceleration structure still has instances"); return 0; }
            }
            if (!fire_metal_before_free(c)) return 0;
            id<MTLAccelerationStructure> accel = c->accels[accel_h];
            size_t at = find_loose(c, accel_h);
            if (at < c->loose_count) {
                c->loose_bytes -= accel.size;
                memmove(&c->loose[at], &c->loose[at + 1], (--c->loose_count - at) * sizeof(c->loose[0]));
            }
            if (c->accel_kept[accel_h]) { c->kept_bytes -= accel.size; c->accel_kept[accel_h] = 0; }
            MTLResourceID rid = accel.gpuResourceID;
            for (int i = 0; i < FIRE_METAL_BUF_SLOTS; ++i) {
                if (c->bound_is_accel[i] && c->bound_addrs[i] == rid._impl) { c->bound_addrs[i] = 0; c->bound_is_accel[i] = 0; }
            }
            fire_metal_retire(c, accel);
            if (c->updatable[accel_h].own) {
                fire_metal_retire(c, c->updatable[accel_h].own);
                // It may have been the largest one. The next update allocates what it needs.
                if (c->update_scratch) fire_metal_retire(c, c->update_scratch);
                c->update_scratch = nil;
            }
            c->updatable[accel_h] = (FireUpdatable){0};
            c->accels[accel_h] = nil;
            return 1;
        }
    }
    return 0;
}
