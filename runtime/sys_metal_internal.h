#ifndef FIRE_SYS_METAL_INTERNAL_H
#define FIRE_SYS_METAL_INTERNAL_H

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "sys_services.h"

#if !defined(__MAC_26_0)
#error "Fire Metal 4 service runtime requires macOS 26.0+ SDK"
#endif

enum {
    FIRE_METAL_MAX_CTXS = 4,
    FIRE_METAL_MAX_LIBS = 32,
    FIRE_METAL_MAX_PSOS = 512,
    FIRE_METAL_MAX_BUFS = 8192,
    FIRE_METAL_MAX_TEXS = 4096,
    FIRE_METAL_MAX_ACCELS = 512,
    FIRE_METAL_RING_SLOTS = 16,
    FIRE_METAL_TIMESTAMPS = 64,
    FIRE_METAL_EVENTS = 64,
    FIRE_METAL_BUF_SLOTS = 11,
    FIRE_METAL_TEX_SLOTS = 8,
    FIRE_METAL_PARAM_SLOT = 11,
    FIRE_METAL_PARAM_U32S = 64,
    FIRE_METAL_PARAM_STRIDE = 256,
    FIRE_METAL_PARAM_BYTES = 2u * 1024u * 1024u,
    // Scratch for all builds in one command buffer. This also bounds the work
    // in it.
    FIRE_METAL_SCRATCH_BYTES = 32u * 1024u * 1024u,
    FIRE_METAL_SCRATCH_MIN = 1u * 1024u * 1024u,
    FIRE_METAL_SCRATCH_SUBMIT = 64u * 1024u,      // builds using this much are worth submitting on their own
    FIRE_METAL_SCRATCH_KEEP = 8u * 1024u * 1024u, // per scratch buffer, while nothing is running
    FIRE_METAL_SCRATCHES = 4,                     // command buffers with builds that can be unfinished at a time
    // Compaction saves memory but costs a wait and a copy. This much stays as it
    // was built.
    FIRE_METAL_KEEP_BYTES = 64u * 1024u * 1024u,
    // Built structures that may wait for compaction together.
    FIRE_METAL_LOOSE_BYTES = 256u * 1024u * 1024u
};

// The longest wait for the driver's report on a command buffer that has finished,
// and how long a batch has to run before Metal.sync waits for its report at all.
#define FIRE_METAL_REPORT_NS (100ull * NSEC_PER_MSEC)
#define FIRE_METAL_SHORT_NS (2ull * NSEC_PER_MSEC)

// A wait fails once the GPU has not finished any command buffer for this long.
#ifndef FIRE_METAL_STALL_MS
#define FIRE_METAL_STALL_MS 120000
#endif

// What fire_metal_begin is asked to order: a command of the program, a runtime
// command that no other runtime command has to precede, or one that reads the
// results of earlier runtime commands or changes what they may be reading.
enum { FIRE_WORK_PROGRAM, FIRE_WORK_BUILD, FIRE_WORK_AFTER_BUILD };

typedef struct API_AVAILABLE(macos(26.0)) {
    id<MTL4CommandAllocator> allocator;
    id<MTL4CommandBuffer> cb;
    id<MTLBuffer> params_buf;
    uint8_t *params_ptr;
    uint64_t params_gpu;
    size_t params_off;
    uint64_t pending_sig;
    size_t scratch_off, scratch_sum; // taken from its scratch buffer, and by all builds
    NSMutableArray<id<MTLAllocation>> *retired; // released only after this command buffer has finished
} FireRingSlot API_AVAILABLE(macos(26.0));

// What Metal.accelUpdate needs to know about a structure from Metal.accelBuild.
typedef struct API_AVAILABLE(macos(26.0)) {
    id<MTLBuffer> own;                          // its indices, or Metal's records of its instances
    uint64_t head[8];                           // the words that an update must repeat
    uint64_t holds[FIRE_METAL_MAX_ACCELS / 64]; // a bit for each structure that its instances show
    size_t build_scratch, refit_scratch;
} FireUpdatable API_AVAILABLE(macos(26.0));

typedef struct API_AVAILABLE(macos(26.0)) {
    int used;
    id<MTLDevice> device;
    id<MTL4CommandQueue> queue;
    // The driver reports on every command buffer, on another thread.
    MTL4CommitFeedbackHandler on_report;
    dispatch_group_t reports;           // entered by a commit, left by its report
    NSMutableArray<NSString *> *faults; // reported errors
    uint64_t unchecked_ns;              // first commit since fire_metal_failed looked, or 0
    id<MTL4ArgumentTable> arg_table;
    id<MTLResidencySet> residency;
    int residency_dirty;
    // Every command buffer signals the next value once it and all earlier ones
    // have finished. The one being recorded will signal seq + 1.
    id<MTLSharedEvent> event;
    uint64_t seq;
    uint8_t lost; // the GPU stopped responding, see fire_metal_wait

    FireRingSlot slots[FIRE_METAL_RING_SLOTS];
    id<MTLBuffer> scratch[FIRE_METAL_SCRATCHES]; // used in turn, see fire_metal_take_scratch
    size_t next_slot;
    int active_slot;
    id<MTL4ComputeCommandEncoder> encoder;
    uint8_t program_open, runtime_open; // commands in this encoder since its last full barrier
    uint8_t runtime_work;               // this command buffer has runtime commands
    uint8_t ordered;                    // this command buffer must start after all earlier ones
    uint64_t pending_wait_seq;          // explicit GPU event wait for the next committed CB (op=5)
    uint64_t event_tokens[FIRE_METAL_EVENTS];
    uint8_t event_valid[FIRE_METAL_EVENTS];
    uint64_t program_seq;               // newest command buffer with commands of the program

    id<MTLLibrary> libs[FIRE_METAL_MAX_LIBS];
    int lib_is_m4[FIRE_METAL_MAX_LIBS];

    id<MTLComputePipelineState> psos[FIRE_METAL_MAX_PSOS];
    int pso_is_m4[FIRE_METAL_MAX_PSOS];

    id<MTLBuffer> bufs[FIRE_METAL_MAX_BUFS];
    size_t buf_lens[FIRE_METAL_MAX_BUFS];
    uint64_t buf_addrs[FIRE_METAL_MAX_BUFS];
    uint8_t buf_private[FIRE_METAL_MAX_BUFS];
    uint8_t buf_mapped[FIRE_METAL_MAX_BUFS];  // wraps memory that goes away with a file mapping or pixel buffer
    uint8_t buf_shaded[FIRE_METAL_MAX_BUFS];  // commands of the program may write it
    uint64_t buf_reads[FIRE_METAL_MAX_BUFS];  // newest command buffer with a build that reads it

    id<MTLTexture> texs[FIRE_METAL_MAX_TEXS];
    uint64_t tex_mips[FIRE_METAL_MAX_TEXS];   // command buffer that generates its mipmaps

    id<MTLAccelerationStructure> accels[FIRE_METAL_MAX_ACCELS];
    uint8_t accel_kept[FIRE_METAL_MAX_ACCELS]; // in use as it was built
    uint16_t loose[FIRE_METAL_MAX_ACCELS];    // built but not used yet, so still replaceable
    size_t loose_count, loose_bytes, kept_bytes;
    id<MTLBuffer> loose_sizes;                // compacted sizes, written by the GPU
    FireUpdatable updatable[FIRE_METAL_MAX_ACCELS]; // never loose, and `own` is nil for all others
    id<MTLBuffer> update_scratch;             // for all updates, see fire_metal_take_scratch
    id<MTLComputePipelineState> gather;       // fills `own`, see sys_metal_rt_dyn.m
    id<MTL4ArgumentTable> gather_table;

    uint32_t pending_u[FIRE_METAL_PARAM_U32S];
    uint64_t bound_addrs[FIRE_METAL_BUF_SLOTS];
    uint8_t bound_is_accel[FIRE_METAL_BUF_SLOTS];
    uint64_t bound_tex_ids[FIRE_METAL_TEX_SLOTS];
    id<MTLComputePipelineState> last_pso;
    uint8_t arg_table_bound;
    uint8_t has_blit;

    uint64_t m3_dispatches;
    uint64_t m4_dispatches;
    uint64_t indirect_dispatches;
    uint64_t barriers;
    uint64_t commits;
    uint64_t total_vram_bytes;

    // Lazily allocated. Only Metal.sync publishes a completed set of samples.
    id<MTL4CounterHeap> timestamps;
    uint64_t timestamp_hz;
    uint64_t pending_timestamps;
    uint64_t completed_timestamps;

    // Lazily allocated public CoreML/IOSurface ANE state (owned by sys_metal_ane.m).
    void *ane_state;
    void (*ane_cleanup)(void *ane_state, uint64_t buf_h);
    int (*ane_wait_gpu)(void *ctx_ptr, uint64_t job_h, int ordered);
} FireMetalCtx API_AVAILABLE(macos(26.0));

void fire_metal_set_err(const char *msg);
void fire_metal_set_errf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
FireMetalCtx *fire_metal_get_ctx(uint64_t h) API_AVAILABLE(macos(26.0));
uint64_t fire_metal_register_buffer(FireMetalCtx *c, id<MTLBuffer> buf, size_t logical_len) API_AVAILABLE(macos(26.0));

// sys_metal_queue.m
int fire_metal_ensure_encoder(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
int fire_metal_begin(FireMetalCtx *c, int work) API_AVAILABLE(macos(26.0));
int fire_metal_commit(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
int fire_metal_param_room(FireMetalCtx *c, size_t bytes) API_AVAILABLE(macos(26.0));
uint64_t fire_metal_finished(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
int fire_metal_wait(FireMetalCtx *c, uint64_t seq) API_AVAILABLE(macos(26.0));
int fire_metal_settle(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
int fire_metal_before_free(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
int fire_metal_failed(FireMetalCtx *c, int clear) API_AVAILABLE(macos(26.0));
void fire_metal_track(FireMetalCtx *c, id<MTLAllocation> object) API_AVAILABLE(macos(26.0));
void fire_metal_retire(FireMetalCtx *c, id<MTLAllocation> object) API_AVAILABLE(macos(26.0));
void fire_metal_flush_residency(FireMetalCtx *c) API_AVAILABLE(macos(26.0));

// sys_metal_core.m
uint64_t fire_metal_mark_timestamp(FireMetalCtx *c, unsigned index) API_AVAILABLE(macos(26.0));

// sys_metal_buf.m
FireMetalCtx *fire_metal_get_buf_ctx(uint64_t ctx, uint64_t buf_h, uint64_t off, uint64_t need) API_AVAILABLE(macos(26.0));
void fire_metal_stage_dispatch(FireMetalCtx *c, uint64_t pso_h, const void *params, size_t params_len) API_AVAILABLE(macos(26.0));

// sys_metal_src.m: the text with its quoted includes in place, or nil after setting the error.
NSString *fire_metal_expand_includes(NSString *path, NSString *text);

// sys_metal_rt.m
int fire_metal_free_accel_slot(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
int fire_metal_settle_accels(FireMetalCtx *c) API_AVAILABLE(macos(26.0));
MTL4BufferRange fire_metal_take_scratch(FireMetalCtx *c, size_t need, int update) API_AVAILABLE(macos(26.0));

// The newest command buffer, including the one being recorded.
static inline uint64_t fire_metal_newest(const FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    return c->seq + (c->active_slot >= 0);
}

#endif
