// Thin updatable acceleration structures: native Metal 4 builds and in-place refits in the compute encoder.
#include "sys_metal_internal.h"

#include <string.h>

// Metal.accelBuild and Metal.accelUpdate read these u64 words from a Store, then a buffer and a byte
// offset for each keyframe. An update must repeat the first HEAD words of the build.
enum { KIND, COUNT, KEYS, POINTS, STRIDE, SOURCE, SOURCE_OFF, FLAGS, HEAD, MAX_KEYS = 64, WORDS = HEAD + 2 * MAX_KEYS };
enum { TRIANGLES = 1, INSTANCES, CURVES }; // from CURVES on, one kind per basis in the order of MTLCurveBasis
enum { REFIT, REBUILD, BUILD };
typedef MTLIndirectAccelerationStructureInstanceDescriptor Placed API_AVAILABLE(macos(26.0));
typedef MTLIndirectAccelerationStructureMotionInstanceDescriptor Moving API_AVAILABLE(macos(26.0));

// Copies p.z 32-bit words per element between strides, and limits each to p.w.
static NSString *const kGather =
    @"#include <metal_stdlib>\n"
    "using namespace metal;\n"
    "kernel void gather(device const uint *src [[buffer(0)]], device uint *dst [[buffer(1)]],\n"
    "                   constant uint4 &p [[buffer(2)]], uint i [[thread_position_in_grid]]) {\n"
    "    for (uint w = 0; w < p.z; ++w) dst[ulong(i) * p.y + w] = min(src[ulong(i) * p.x + w], p.w);\n"
    "}\n";

static int fail(const char *msg) { fire_metal_set_err(msg); return 0; }

static int ensure_gather(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    if (c->gather_table) return 1;
    NSError *err = nil;
    id<MTLFunction> fn = [[c->device newLibraryWithSource:kGather options:nil error:&err] newFunctionWithName:@"gather"];
    if (fn) c->gather = [c->device newComputePipelineStateWithFunction:fn error:&err];
    MTL4ArgumentTableDescriptor *atd = [[MTL4ArgumentTableDescriptor alloc] init];
    atd.maxBufferBindCount = 3;
    if (c->gather) c->gather_table = [c->device newArgumentTableWithDescriptor:atd error:&err];
    if (!c->gather_table) fire_metal_set_err(err.localizedDescription.UTF8String ?: "Acceleration structure setup failed");
    return c->gather_table != nil;
}

// n elements of `size` bytes, `stride` bytes apart, must lie inside the buffer.
static int in_buffer(FireMetalCtx *c, uint64_t h, uint64_t off, uint64_t n, uint64_t stride, uint64_t size) API_AVAILABLE(macos(26.0)) {
    if (h == 0 || h >= FIRE_METAL_MAX_BUFS || !c->bufs[h]) return fail("Invalid buffer handle in acceleration structure input");
    if (off % 4) return fail("Acceleration structure offsets must be multiples of 4");
    uint64_t len = c->buf_lens[h];
    if (off > len || len - off < size || n - 1 > (len - off - size) / stride) return fail("Acceleration structure input does not fit its buffer");
    return 1;
}

static uint64_t segment_points(const uint64_t *r) { return r[KIND] - CURVES == MTLCurveBasisLinear ? 2 : 4; }

static int read_words(FireMetalCtx *c, uint64_t store, uint64_t off, uint64_t *r) API_AVAILABLE(macos(26.0)) {
    _Static_assert(sizeof(((FireUpdatable *)0)->head) == HEAD * 8, "words that an update must repeat");
    memcpy(r, fire_sys_store_ptr(store, off, HEAD * 8, 0), HEAD * 8);
    if (r[KIND] < TRIANGLES || r[KIND] > CURVES + MTLCurveBasisBezier) return fail("Unknown acceleration structure kind");
    const int inst = r[KIND] == INSTANCES, curve = r[KIND] >= CURVES;
    const uint64_t points = inst ? r[COUNT] : r[POINTS];
    const uint64_t size = inst ? sizeof(MTLPackedFloat4x3) : curve ? 16 : 12; // position, or position and radius
    if (r[COUNT] == 0 || r[COUNT] > (inst ? 1000000 : 100000000)) return fail("Acceleration structure count out of range");
    if (points < (curve ? segment_points(r) : 1) || points > UINT32_MAX) return fail("Acceleration structure point count out of range");
    if (r[KEYS] == 0 || r[KEYS] > MAX_KEYS) return fail("Acceleration structure keyframe count out of range");
    if (r[FLAGS] > (curve ? MTLCurveEndCapsSphere : 0)) return fail("Unknown acceleration structure flags");
    if (r[STRIDE] % 4 || r[STRIDE] < size || r[STRIDE] > 65536) return fail("Invalid acceleration structure stride");
    memcpy(r + HEAD, fire_sys_store_ptr(store, off + HEAD * 8, r[KEYS] * 16, 0), r[KEYS] * 16);
    for (uint64_t *k = r + HEAD; k < r + HEAD + 2 * r[KEYS]; k += 2) if (!in_buffer(c, k[0], k[1], points, r[STRIDE], size)) return 0;
    return 1;
}

// What the structure keeps for its updates: a copy of the indices, or Metal's instance records. With
// motion the records name a run of transforms behind them, one per keyframe. The caller may free or
// change its own indices and instance words after the build.
static id<MTLBuffer> make_own(FireMetalCtx *c, const uint64_t *r, uint64_t *holds) API_AVAILABLE(macos(26.0)) {
    const uint64_t n = r[COUNT], keys = r[KEYS], index = r[KIND] == TRIANGLES ? 12 : 4;
    const int inst = r[KIND] == INSTANCES;
    if (!inst && !in_buffer(c, r[SOURCE], r[SOURCE_OFF], n, index, index)) return nil;
    const uint8_t *src = inst ? fire_sys_store_ptr(r[SOURCE], r[SOURCE_OFF], n * 16, 0) : NULL;
    uint32_t w[4]; // options, mask, intersection function table offset, structure handle
    for (uint64_t i = 0; inst && i < n; ++i) {
        memcpy(w, src + i * 16, 16);
        if (w[3] == 0 || w[3] >= FIRE_METAL_MAX_ACCELS || !c->accels[w[3]]) { fail("Invalid acceleration structure handle in instance"); return nil; }
        if (w[0] > 15) { fail("Unknown instance options"); return nil; }
        holds[w[3] / 64] |= 1ull << w[3] % 64;
    }
    // Structures that are built once may be replaced here, by copies with other ids. After this they stay.
    if (inst && !fire_metal_settle_accels(c)) return nil;
    MTLResourceID ids[FIRE_METAL_MAX_ACCELS];
    for (uint64_t h = 1; h < FIRE_METAL_MAX_ACCELS; ++h) if (holds[h / 64] >> h % 64 & 1) ids[h] = c->accels[h].gpuResourceID;

    id<MTLBuffer> own = [c->device newBufferWithLength:n * (!inst ? index : keys == 1 ? sizeof(Placed) : sizeof(Moving) + keys * sizeof(MTLPackedFloat4x3))
                                               options:inst ? MTLResourceStorageModeShared : MTLResourceStorageModePrivate];
    if (!own) fail("Failed allocating acceleration structure inputs");
    for (uint64_t i = 0; own && inst && i < n; ++i) {
        memcpy(w, src + i * 16, 16);
        if (keys == 1) ((Placed *)own.contents)[i] = (Placed){ .options = w[0], .mask = w[1], .intersectionFunctionTableOffset = w[2],
            .userID = (uint32_t)i, .accelerationStructureID = ids[w[3]] };
        else ((Moving *)own.contents)[i] = (Moving){ .options = w[0], .mask = w[1], .intersectionFunctionTableOffset = w[2],
            .userID = (uint32_t)i, .accelerationStructureID = ids[w[3]], .motionTransformsStartIndex = (uint32_t)(i * keys),
            .motionTransformsCount = (uint32_t)keys, .motionEndTime = 1.0f };
    }
    return own;
}

// `size` bytes at `skip` in every point of a keyframe.
static MTL4BufferRange key_range(FireMetalCtx *c, const uint64_t *r, uint64_t key, uint64_t skip, uint64_t size) API_AVAILABLE(macos(26.0)) {
    const uint64_t *k = r + HEAD + 2 * key;
    return MTL4BufferRangeMake(c->buf_addrs[k[0]] + k[1] + skip, (r[POINTS] - 1) * r[STRIDE] + size);
}

// tables is the address of one buffer range per keyframe, then of one per keyframe for the radii.
// The classes for motion differ from the others only in these properties.
static MTL4AccelerationStructureGeometryDescriptor *describe_geometry(FireMetalCtx *c, id<MTLBuffer> own, const uint64_t *r, uint64_t tables) API_AVAILABLE(macos(26.0)) {
    const uint64_t keys = r[KEYS], bytes = keys * sizeof(MTL4BufferRange);
    const MTL4BufferRange indices = MTL4BufferRangeMake(own.gpuAddress, own.length);
    if (r[KIND] == TRIANGLES) {
        MTL4AccelerationStructureTriangleGeometryDescriptor *g;
        if (keys == 1) {
            g = [[MTL4AccelerationStructureTriangleGeometryDescriptor alloc] init];
            g.vertexBuffer = key_range(c, r, 0, 0, 12);
        } else {
            MTL4AccelerationStructureMotionTriangleGeometryDescriptor *m = [[MTL4AccelerationStructureMotionTriangleGeometryDescriptor alloc] init];
            m.vertexBuffers = MTL4BufferRangeMake(tables, bytes);
            g = (id)m;
        }
        g.vertexStride = (NSUInteger)r[STRIDE];
        g.indexBuffer = indices;
        g.indexType = MTLIndexTypeUInt32;
        g.triangleCount = (NSUInteger)r[COUNT];
        return g;
    }
    MTL4AccelerationStructureCurveGeometryDescriptor *g;
    if (keys == 1) {
        g = [[MTL4AccelerationStructureCurveGeometryDescriptor alloc] init];
        g.controlPointBuffer = key_range(c, r, 0, 0, 12);
        g.radiusBuffer = key_range(c, r, 0, 12, 4);
    } else {
        MTL4AccelerationStructureMotionCurveGeometryDescriptor *m = [[MTL4AccelerationStructureMotionCurveGeometryDescriptor alloc] init];
        m.controlPointBuffers = MTL4BufferRangeMake(tables, bytes);
        m.radiusBuffers = MTL4BufferRangeMake(tables + bytes, bytes);
        g = (id)m;
    }
    g.controlPointCount = (NSUInteger)r[POINTS];
    g.controlPointStride = g.radiusStride = (NSUInteger)r[STRIDE];
    g.indexBuffer = indices;
    g.indexType = MTLIndexTypeUInt32;
    g.segmentCount = (NSUInteger)r[COUNT];
    g.segmentControlPointCount = (NSUInteger)segment_points(r);
    g.curveBasis = (MTLCurveBasis)(r[KIND] - CURVES);
    g.curveEndCaps = (MTLCurveEndCaps)r[FLAGS];
    return g;
}

static MTL4AccelerationStructureDescriptor *describe(FireMetalCtx *c, id<MTLBuffer> own, const uint64_t *r, uint64_t tables) API_AVAILABLE(macos(26.0)) {
    const uint64_t n = r[COUNT], keys = r[KEYS];
    MTL4AccelerationStructureDescriptor *out;
    if (r[KIND] == INSTANCES) {
        MTL4InstanceAccelerationStructureDescriptor *d = [[MTL4InstanceAccelerationStructureDescriptor alloc] init];
        const uint64_t records = n * (keys == 1 ? sizeof(Placed) : sizeof(Moving));
        d.instanceDescriptorBuffer = MTL4BufferRangeMake(own.gpuAddress, records);
        d.instanceCount = (NSUInteger)n;
        if (keys > 1) {
            d.instanceDescriptorType = MTLAccelerationStructureInstanceDescriptorTypeIndirectMotion;
            d.motionTransformBuffer = MTL4BufferRangeMake(own.gpuAddress + records, own.length - records);
            d.motionTransformCount = (NSUInteger)(n * keys);
        }
        out = d;
    } else {
        MTL4AccelerationStructureGeometryDescriptor *g = describe_geometry(c, own, r, tables);
        g.opaque = YES;
        MTL4PrimitiveAccelerationStructureDescriptor *d = [[MTL4PrimitiveAccelerationStructureDescriptor alloc] init];
        d.geometryDescriptors = @[g];
        d.motionKeyframeCount = (NSUInteger)keys;
        out = d;
    }
    out.usage = MTLAccelerationStructureUsageRefit;
    return out;
}

// Records the work and returns. An update changes what a trace or a build may still be reading, so on
// the GPU it waits for all earlier work. A new structure does too, once its copy of the inputs is made.
static int encode(FireMetalCtx *c, id<MTLAccelerationStructure> accel, const FireUpdatable *u, const uint64_t *r, int op) API_AVAILABLE(macos(26.0)) {
    const int inst = r[KIND] == INSTANCES, copy = inst || op == BUILD;
    const uint64_t keys = r[KEYS], tables = inst || keys == 1 ? 0 : 2 * keys * sizeof(MTL4BufferRange);
    const size_t arena = copy || tables ? (size_t)(16 + tables + 255) & ~(size_t)255 : 0;
    if (!ensure_gather(c) || !fire_metal_param_room(c, arena)) return 0;
    const MTL4BufferRange scratch = fire_metal_take_scratch(c, op == REFIT ? u->refit_scratch : u->build_scratch, op != BUILD);
    if (!scratch.bufferAddress) return c->lost ? 0 : fail("Failed allocating acceleration structure scratch memory");
    if (!fire_metal_begin(c, op == BUILD ? FIRE_WORK_BUILD : FIRE_WORK_AFTER_BUILD)) return 0;
    if (op == BUILD) { fire_metal_track(c, accel); fire_metal_track(c, u->own); }

    id<MTL4ComputeCommandEncoder> enc = c->encoder;
    id<MTLBuffer> own = u->own;
    FireRingSlot *s = &c->slots[c->active_slot];
    uint8_t *constants = s->params_ptr + s->params_off;
    uint64_t constants_gpu = s->params_gpu + s->params_off;
    s->params_off += arena;
    for (uint64_t k = 0; k < keys && tables; ++k) {
        MTL4BufferRange *range = (MTL4BufferRange *)(constants + 16) + k;
        range[0] = key_range(c, r, k, 0, 12);
        range[keys] = key_range(c, r, k, r[KIND] == TRIANGLES ? 0 : 12, 4);
    }
    if (copy) {
        // Fill `own`: every index once, or the transforms of each keyframe.
        const uint32_t w = r[KIND] == TRIANGLES ? 3 : 1;
        uint32_t idx[4] = { w, w, w, (uint32_t)(r[POINTS] - (r[KIND] == TRIANGLES ? 1 : segment_points(r))) };
        uint32_t xf[4] = { (uint32_t)(r[STRIDE] / 4), keys == 1 ? sizeof(Placed) / 4 : 12 * (uint32_t)keys, 12, UINT32_MAX };
        memcpy(constants, inst ? xf : idx, 16);
        if (c->last_pso != c->gather) { [enc setComputePipelineState:c->gather]; c->last_pso = c->gather; }
        [enc setArgumentTable:c->gather_table]; c->arg_table_bound = 0;
        [c->gather_table setAddress:constants_gpu atIndex:2];
        for (uint64_t k = 0; k < (inst ? keys : 1); ++k) {
            const uint64_t *from = inst ? r + HEAD + 2 * k : r + SOURCE;
            [c->gather_table setAddress:c->buf_addrs[from[0]] + from[1] atIndex:0];
            [c->gather_table setAddress:own.gpuAddress + (keys == 1 || !inst ? 0 : r[COUNT] * sizeof(Moving) + k * sizeof(MTLPackedFloat4x3)) atIndex:1];
            [enc dispatchThreads:MTLSizeMake((NSUInteger)r[COUNT], 1, 1) threadsPerThreadgroup:MTLSizeMake(64, 1, 1)];
        }
        if (!fire_metal_begin(c, FIRE_WORK_AFTER_BUILD)) return 0;
    }
    if (op == REFIT) [enc refitAccelerationStructure:accel descriptor:describe(c, own, r, constants_gpu + 16) destination:nil scratchBuffer:scratch];
    else [enc buildAccelerationStructure:accel descriptor:describe(c, own, r, constants_gpu + 16) scratchBuffer:scratch];
    return 1;
}

// The CPU must not overwrite an input before the command buffer being recorded has finished.
static int note_read(FireMetalCtx *c, uint64_t h) API_AVAILABLE(macos(26.0)) {
    c->buf_reads[h] = fire_metal_newest(c);
    return c->buf_mapped[h];
}

// Call when the context knows the structure, because a GPU that stopped responding may still be using it.
static int note_reads(FireMetalCtx *c, const uint64_t *r, int op) API_AVAILABLE(macos(26.0)) {
    int mapped = op == BUILD && r[KIND] != INSTANCES ? note_read(c, r[SOURCE]) : 0;
    for (uint64_t k = 0; k < r[KEYS]; ++k) mapped |= note_read(c, r[HEAD + 2 * k]);
    // The program may close a file mapping as soon as this returns.
    return !mapped || fire_metal_wait(c, fire_metal_newest(c));
}

uint64_t fire_sys_metal_dyn_build(uint64_t ctx, uint64_t store, uint64_t off) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || !c->device.supportsRaytracing) return fail("Raytracing unsupported");
            uint64_t r[WORDS];
            if (!read_words(c, store, off, r)) return 0;
            const int slot = fire_metal_free_accel_slot(c);
            if (!slot) return 0;
            FireUpdatable u = {0};
            memcpy(u.head, r, sizeof(u.head));
            u.own = make_own(c, r, u.holds);
            if (!u.own) return 0;
            MTLAccelerationStructureSizes sizes = [c->device accelerationStructureSizesWithDescriptor:describe(c, u.own, r, u.own.gpuAddress)];
            u.build_scratch = sizes.buildScratchBufferSize;
            u.refit_scratch = sizes.refitScratchBufferSize;
            id<MTLAccelerationStructure> accel = [c->device newAccelerationStructureWithSize:sizes.accelerationStructureSize];
            if (!accel) return fail("Failed allocating acceleration structure");
            if (!encode(c, accel, &u, r, BUILD)) return 0;
            c->accels[slot] = accel; c->updatable[slot] = u;
            return note_reads(c, r, BUILD) ? (uint64_t)slot : 0;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_dyn_update(uint64_t ctx, uint64_t accel_h, uint64_t store, uint64_t off, uint64_t rebuild) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c) return 0;
            if (accel_h == 0 || accel_h >= FIRE_METAL_MAX_ACCELS || !c->accels[accel_h]) return fail("Invalid acceleration structure handle");
            const FireUpdatable *u = &c->updatable[accel_h];
            if (!u->own) return fail("Metal.accelUpdate needs a structure from Metal.accelBuild");
            uint64_t r[WORDS];
            if (!read_words(c, store, off, r)) return 0;
            if (memcmp(u->head, r, sizeof(u->head)) != 0) return fail("Metal.accelUpdate must keep the kind, counts, stride and source of the build");
            const int op = rebuild ? REBUILD : REFIT;
            return encode(c, c->accels[accel_h], u, r, op) && note_reads(c, r, op);
        }
    }
    return 0;
}
