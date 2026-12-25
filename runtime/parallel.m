// Checked map runtime. Only linked for programs using .map(). One map runs at
// a time. Within it, only the CPU sum of a range uses more than one core.
#import "metal.h"
#include "plan.h"
#include <dispatch/dispatch.h>
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t (*Scalar)(uint64_t);
typedef void (*Vector)(const uint32_t *, uint32_t *, uint64_t);

// Borrow shared output only until the next map. The command must finish
// before the CPU reads it or another dispatch can overwrite these buffers.
static const uint32_t *gpuMap(const char *source, const uint32_t *list, uint32_t count) {
    static id<MTLBuffer> input, output;
    static uint32_t rangeLength;
    @autoreleasepool {
        id<MTLComputePipelineState> pipeline = fire_pipeline(source, @"fire_map");
        size_t bytes = count * sizeof(uint32_t);
        if (input.length < bytes || list) rangeLength = 0;
        if (!pipeline || !fire_reserve(&input, bytes) || !fire_reserve(&output, bytes)) return NULL;
        uint32_t *src = input.contents;
        if (list) memcpy(src, list, bytes);
        else if (count > rangeLength) {
            for (uint32_t i = rangeLength; i < count; i++) src[i] = i;
            rangeLength = count;
        }
        id<MTLCommandBuffer> cmd = [fire_queue() commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        if (!enc) return NULL;
        [enc setComputePipelineState:pipeline];
        [enc setBuffer:input offset:0 atIndex:0];
        [enc setBuffer:output offset:0 atIndex:1];
        [enc setBytes:&count length:sizeof(count) atIndex:2];
        NSUInteger group = MIN(256, pipeline.maxTotalThreadsPerThreadgroup);
        [enc dispatchThreadgroups:MTLSizeMake((count + group - 1) / group, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(group, 1, 1)];
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        return cmd.status == MTLCommandBufferStatusCompleted ? output.contents : NULL;
    }
}

// A sum keeps no outputs. Each chunk reuses two buffers that fit in the L1
// cache instead of streaming the range and its results through memory.
enum { BLOCK = 4096, CHUNK_BLOCKS = 4, MAX_CHUNKS = 64 };
typedef struct {
    Scalar scalar;
    Vector vector;
    uint64_t count, blocks, chunks;
    _Atomic uint64_t total;
} RangeSum;

static void sumChunk(void *context, size_t chunk) {
    RangeSum *s = context;
    uint32_t in[BLOCK], out[BLOCK];
    uint64_t total = 0;
    const uint64_t end = s->blocks * (chunk + 1) / s->chunks;
    for (uint64_t block = s->blocks * chunk / s->chunks; block < end; block++) {
        const uint64_t first = block * BLOCK, n = MIN((uint64_t)BLOCK, s->count - first), lanes = n - n % 4;
        for (uint64_t i = 0; i < n; i++) in[i] = (uint32_t)(first + i);
        // The NEON loop in mapcode.fire runs once before testing its count.
        if (lanes) s->vector(in, out, lanes);
        for (uint64_t i = lanes; i < n; i++) out[i] = (uint32_t)s->scalar(in[i]);
        for (uint64_t i = 0; i < n; i++) total += out[i];
    }
    atomic_fetch_add_explicit(&s->total, total, memory_order_relaxed);
}

// Every output fits 32 bits and is added once, so the order cannot matter.
static uint64_t sumRange(uint64_t count, Scalar scalar, Vector vector) {
    const uint64_t blocks = (count + BLOCK - 1) / BLOCK;
    RangeSum s = {scalar, vector, count, blocks, MAX(1, MIN(blocks / CHUNK_BLOCKS, (uint64_t)MAX_CHUNKS)), 0};
    dispatch_apply_f((size_t)s.chunks, DISPATCH_APPLY_AUTO, &s, sumChunk);
    return s.total;
}

static void fatal(const char *reason) {
    fprintf(stderr, "Fire parallel: %s\n", reason);
    exit(1);
}

// The generated callback receives non-overlapping buffers in groups of four.
// Only the scalar path is allowed to return full-width, unproven u64 results.
void fire_parallel(const char *label, const uint32_t *list, uint64_t count, uint64_t sum,
                   Scalar scalar, Vector vector, const char *shader, uint64_t cost) {
    if (!scalar || count > 16777216) fatal("invalid map");
    const char *mode = fire_backend();
    const uint64_t start = getenv("FIRE_TRACE") ? fire_clock() : 0;
    bool automatic = !strcmp(mode, "auto"), metal = !strcmp(mode, "metal"), neon = !strcmp(mode, "neon");
    if (!automatic && !metal && !neon && strcmp(mode, "scalar")) fatal("expected auto, scalar, neon or metal");
    // A first Metal map compiles its pipeline, which alone outlasts most sums on
    // all cores. Repeated maps break even near this many lane instructions.
    bool tryGPU = metal || (automatic && count >= 1048576 && count * cost >= 4294967296);
    bool tryCPU = neon || metal || (automatic && count >= 32);
    const uint32_t *out = NULL;
    const char *used = "scalar";
    uint64_t total = 0;
    bool summed = false;
    if (tryGPU && vector && shader && count) {
        out = gpuMap(shader, list, count);
        if (out) used = "metal";
    }
    if (!out && tryCPU && vector && count >= 4 && sum && !list) {
        total = sumRange(count, scalar, vector);
        summed = true;
        used = "neon";
    } else if (!out && tryCPU && vector && count >= 4) {
        static uint32_t *range, *results;
        static size_t capacity;
        if (count > capacity) {
            uint32_t *space = malloc(count * 2 * sizeof(uint32_t));
            if (space) {
                free(range);
                range = space;
                results = space + count;
                capacity = count;
                for (uint32_t i = 0; i < count; i++) range[i] = i;
            }
        }
        if (count <= capacity) {
            const uint32_t *src = list ? list : range;
            uint64_t lanes = count - count % 4;
            vector(src, results, lanes);
            for (uint64_t i = lanes; i < count; i++) results[i] = (uint32_t)scalar(src[i]);
            out = results;
            used = "neon";
        }
    }
    printf("%s = %s", label, sum ? "" : "[");
    for (uint64_t i = 0; i < count && !summed; i++) {
        uint64_t v = out ? out[i] : scalar(list ? list[i] : i);
        if (sum) total += v;
        else printf("%s%" PRIu64, i ? ", " : "", v);
    }
    if (sum) printf("%" PRIu64 "\n", total);
    else puts("]");
    if (start) fprintf(stderr, "map: n=%" PRIu64 " requested=%s used=%s ns=%" PRIu64 "\n",
                       count, mode, used, fire_clock() - start);
}
