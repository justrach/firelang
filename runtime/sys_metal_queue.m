// Thin Metal 4 command stream: ring slots, ordering, waits and deferred release.
//
// A program orders its own dispatches, copies and fills with Metal.barrier. The
// runtime also records commands the program does not see, such as acceleration
// structure builds, and has to order those itself: fire_metal_begin does it
// within a command buffer, fire_metal_commit between command buffers.
#include "sys_metal_internal.h"

#include <time.h>

void fire_metal_track(FireMetalCtx *c, id<MTLAllocation> object) API_AVAILABLE(macos(26.0)) {
    [c->residency addAllocation:object];
    c->residency_dirty = 1;
}

static void untrack(FireMetalCtx *c, id<MTLAllocation> object) API_AVAILABLE(macos(26.0)) {
    [c->residency removeAllocation:object];
    c->residency_dirty = 1;
}

// Only running work needs residency, so this runs once for each commit.
void fire_metal_flush_residency(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    if (c->residency_dirty) { [c->residency requestResidency]; [c->residency commit]; c->residency_dirty = 0; }
}

// The newest finished command buffer. Lets go of what finished ones were using.
uint64_t fire_metal_finished(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    uint64_t done = c->event.signaledValue;
    for (size_t i = 0; i < FIRE_METAL_RING_SLOTS; ++i) {
        FireRingSlot *s = &c->slots[i];
        if (!s->pending_sig || s->pending_sig > done) continue;
        s->pending_sig = 0;
        for (id<MTLAllocation> object in s->retired) untrack(c, object);
        [s->retired removeAllObjects];
    }
    // With nothing recorded or running, do not hold on to the scratch memory of a large scene.
    for (size_t i = 0; c->active_slot < 0 && done >= c->seq && i < FIRE_METAL_SCRATCHES; ++i) {
        if (c->scratch[i].length > FIRE_METAL_SCRATCH_KEEP) { untrack(c, c->scratch[i]); c->scratch[i] = nil; }
    }
    return done;
}

// Release an object once no command buffer can be using it. Signals arrive in
// order, so the newest command buffer is the last one that has to finish.
void fire_metal_retire(FireMetalCtx *c, id<MTLAllocation> object) API_AVAILABLE(macos(26.0)) {
    size_t last = c->active_slot >= 0 ? (size_t)c->active_slot : (c->next_slot + FIRE_METAL_RING_SLOTS - 1) % FIRE_METAL_RING_SLOTS;
    if (c->active_slot >= 0 || c->slots[last].pending_sig) [c->slots[last].retired addObject:object];
    else untrack(c, object);
}

static int reported_fault(FireMetalCtx *c, int clear) API_AVAILABLE(macos(26.0)) {
    @synchronized (c->faults) {
        if (!c->faults.count) return 0;
        fire_metal_set_errf("GPU command buffer failed: %s", c->faults.firstObject.UTF8String);
        if (clear) [c->faults removeAllObjects];
        return 1;
    }
}

// Has a finished command buffer failed? The report comes a little after the
// completion event. A short batch does not wait for it, and a longer one waits
// at most 3 % of the time since its first submission. A report that comes even
// later counts at the next call.
int fire_metal_failed(FireMetalCtx *c, int clear) API_AVAILABLE(macos(26.0)) {
    uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW), batch = c->unchecked_ns ? now - c->unchecked_ns : 0;
    if (batch > FIRE_METAL_SHORT_NS) {
        // Sleep until the feedback handlers finish or the existing budget
        // expires. A timeout must still check for faults already delivered.
        uint64_t budget = MIN(batch / 32, FIRE_METAL_REPORT_NS);
        dispatch_group_wait(c->reports, dispatch_time(DISPATCH_TIME_NOW, (int64_t)budget));
    }
    c->unchecked_ns = 0;
    return reported_fault(c, clear);
}

static int lost(void) {
    fire_metal_set_err("The GPU stopped responding, this Metal context is lost");
    return 0;
}

// Wait until a command buffer and all earlier ones have finished, submitting it
// first if it is still being recorded. A GPU that finishes nothing for
// FIRE_METAL_STALL_MS, or for a second after it reported an error, is not
// coming back. From then on the context records and submits nothing, and keeps
// every object the GPU could still be using.
int fire_metal_wait(FireMetalCtx *c, uint64_t seq) API_AVAILABLE(macos(26.0)) {
    if (seq > c->seq && !fire_metal_commit(c)) return 0;
    uint64_t done = c->event.signaledValue;
    for (uint64_t spins = 0; done < seq && !c->lost && spins < 8192ull; ++spins) done = c->event.signaledValue;
    for (uint64_t idle = 0; done < seq && !c->lost; ) {
        [c->event waitUntilSignaledValue:seq timeoutMS:100];
        uint64_t now = c->event.signaledValue;
        idle = now == done ? idle + 100 : 0;
        if (idle >= FIRE_METAL_STALL_MS || (idle >= 1000 && reported_fault(c, 0))) c->lost = 1;
        done = now;
    }
    if (done < seq) return lost();
    fire_metal_finished(c);
    return 1;
}

// Wait for everything recorded so far and publish its timestamps.
int fire_metal_settle(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    if (!fire_metal_wait(c, fire_metal_newest(c))) return 0;
    c->pending_wait_seq = 0;
    if (c->pending_timestamps) {
        c->completed_timestamps = c->pending_timestamps;
        c->pending_timestamps = 0;
    }
    return 1;
}

// Freeing an object waits for the program's own commands, as if by Metal.sync.
// Builds need no wait, because fire_metal_retire keeps what they use.
int fire_metal_before_free(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    return c->pending_timestamps || c->program_seq > fire_metal_finished(c) ? fire_metal_settle(c) : 1;
}

int fire_metal_ensure_encoder(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    if (c->lost) return lost();
    if (c->encoder) return 1;
    if (c->active_slot < 0) {
        FireRingSlot *s = &c->slots[c->next_slot];
        if (!fire_metal_wait(c, s->pending_sig)) return 0;
        [s->allocator reset];
        [s->cb beginCommandBufferWithAllocator:s->allocator];
        s->params_off = s->scratch_off = s->scratch_sum = 0;
        c->active_slot = (int)c->next_slot;
        c->next_slot = (c->next_slot + 1) % FIRE_METAL_RING_SLOTS;
    }
    c->encoder = [c->slots[c->active_slot].cb computeCommandEncoder];
    if (!c->encoder) { fire_metal_set_err("computeCommandEncoder failed"); return 0; }
    return 1;
}

// Call before every command. The first command of the program after runtime
// work waits for it, and runtime work waits for the program, because either may
// read or overwrite what the other wrote. Builds do not wait for one another.
int fire_metal_begin(FireMetalCtx *c, int work) API_AVAILABLE(macos(26.0)) {
    if (!fire_metal_ensure_encoder(c)) return 0;
    if ((work != FIRE_WORK_PROGRAM && c->program_open) || (work != FIRE_WORK_BUILD && c->runtime_open)) {
        MTLStages all = MTLStageDispatch | MTLStageBlit | MTLStageAccelerationStructure;
        [c->encoder barrierAfterEncoderStages:all beforeEncoderStages:all visibilityOptions:MTL4VisibilityOptionDevice];
        c->program_open = c->runtime_open = 0;
    }
    if (work == FIRE_WORK_PROGRAM) { c->program_open = 1; c->program_seq = fire_metal_newest(c); }
    else c->runtime_open = c->runtime_work = 1;
    return 1;
}

// Submit what has been recorded. Metal 4 runs command buffers in any order. One
// with runtime work starts after all earlier ones and finishes before any later
// one, and so does one that continues the program's encoder (c->ordered).
int fire_metal_commit(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    @autoreleasepool {
        fire_metal_flush_residency(c);
        if (c->active_slot < 0) return 1;
        if (c->lost) return lost();
        if (c->encoder) { [c->encoder endEncoding]; c->encoder = nil; }
        FireRingSlot *s = &c->slots[c->active_slot];
        [s->cb endCommandBuffer];
        id<MTL4CommandBuffer> cb = s->cb;
        uint64_t wait_val = c->pending_wait_seq;
        if ((c->ordered || c->runtime_work) && c->seq > wait_val) wait_val = c->seq;
        if (wait_val > 0 && c->event.signaledValue < wait_val) [c->queue waitForEvent:c->event value:wait_val];
        if (!c->unchecked_ns) c->unchecked_ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        dispatch_group_enter(c->reports);
        // Never reused: only the first commit with an options object got a report.
        MTL4CommitOptions *options = [MTL4CommitOptions new];
        [options addFeedbackHandler:c->on_report];
        [c->queue commit:&cb count:1 options:options];
        [c->queue signalEvent:c->event value:++c->seq];
        s->pending_sig = c->seq;
        c->active_slot = -1;
        c->ordered = c->runtime_work;
        c->pending_wait_seq = 0;
        c->runtime_work = c->program_open = c->runtime_open = 0;
        c->last_pso = nil; c->arg_table_bound = 0; c->has_blit = 0;
        c->commits++;
        return 1;
    }
}

// Make room for constants in the command buffer being recorded, or submit it
// and go on in the next one.
int fire_metal_param_room(FireMetalCtx *c, size_t bytes) API_AVAILABLE(macos(26.0)) {
    if (c->active_slot < 0 || c->slots[c->active_slot].params_off + bytes <= FIRE_METAL_PARAM_BYTES) return 1;
    if (!fire_metal_commit(c)) return 0;
    // Metal.barrier orders work within one encoder. A transparent
    // parameter rollover must also order the next command buffer.
    // It waits on the GPU so the CPU can keep encoding into the ring.
    c->ordered = 1;
    return 1;
}
