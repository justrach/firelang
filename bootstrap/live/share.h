// A fresh anonymous mapping for the current compiler child and its workers.
// No controller, helper or later edit can see this table. Each slot changes
// at most twice: empty -> writing -> PROVED or REFUTED. A worker killed
// mid-write leaves a permanent miss. No lock, spinning or reclamation.
#include <stdatomic.h>
enum { SHARE_SLOTS = 4096, SHARE_PROBES = 4, SHARE_WRITING = 1 };
typedef struct {
    atomic_uint state;
    Digest key;
} ShareSlot;
typedef struct {
    atomic_uint solved, reused, published;
    ShareSlot entries[SHARE_SLOTS];
} ShareTable;
static struct {
    ShareTable *table;
    int enabled, stats, pending;
    Digest key;                // process-private until a local solve completes
    uint64_t mode;
} share;

static void share_begin(void) {
    const char *use = getenv("FIRE_LIVE_SHARE"), *stats = getenv("FIRE_LIVE_SHARE_STATS");
    // A cold worker has no prior in-memory answers and normally skips
    // canonicalization entirely. Share only where workers already compute
    // keys. The table is always empty at the beginning of an edit.
    share.enabled = enabled && populated && use && !strcmp(use, "1");
    share.stats = stats && !strcmp(stats, "1");
    if (!share.enabled && !share.stats) return;
    // The protocol requires atomics that never take a process-local lock.
    if (ATOMIC_INT_LOCK_FREE != 2 || !(share.table = live_shared(sizeof *share.table))) {
        share.enabled = share.stats = 0;
        return;
    }
    atomic_init(&share.table->solved, 0);
    atomic_init(&share.table->reused, 0);
    atomic_init(&share.table->published, 0);
    if (share.enabled)
        for (unsigned i = 0; i < SHARE_SLOTS; ++i)
            atomic_init(&share.table->entries[i].state, 0);
}

static ShareSlot *share_slot(const Digest key, unsigned offset) {
    uint32_t index;
    memcpy(&index, key, sizeof index);
    return &share.table->entries[(index + offset) % SHARE_SLOTS];
}

// Only workers consult this table. The main compiler checks the original
// wFind record (scope, prefix and budget) or performs its own local solve.
static unsigned share_lookup(const Digest key) {
    for (unsigned i = 0; i < SHARE_PROBES; ++i) {
        ShareSlot *slot = share_slot(key, i);
        unsigned state = atomic_load_explicit(&slot->state, memory_order_acquire);
        if (!state) break;
        if ((state == PROVED || state == REFUTED) && !memcmp(key, slot->key, sizeof(Digest))) {
            if (share.stats) atomic_fetch_add_explicit(&share.table->reused, 1, memory_order_relaxed);
            return state;
        }
    }
    return 0;
}

static void share_publish(const Digest key, unsigned answer) {
    for (unsigned i = 0; i < SHARE_PROBES; ++i) {
        ShareSlot *slot = share_slot(key, i);
        unsigned state = atomic_load_explicit(&slot->state, memory_order_acquire);
        if (state == SHARE_WRITING) return;
        if (state && !memcmp(key, slot->key, sizeof(Digest))) return;
        if (state) continue;
        if (!atomic_compare_exchange_strong_explicit(&slot->state, &state, SHARE_WRITING,
                                                     memory_order_relaxed, memory_order_relaxed)) return;
        memcpy(slot->key, key, sizeof(Digest));
        atomic_store_explicit(&slot->state, answer, memory_order_release);
        if (share.stats) atomic_fetch_add_explicit(&share.table->published, 1, memory_order_relaxed);
        return;
    }
}

// Called only for actual solver queries. In particular, fabricated successes
// while walking another worker's group and inconclusive replies never enter.
uint64_t fire_share_result(uint64_t mode, uint64_t verdict, uint64_t main_process) {
    if (share.stats && !main_process)
        atomic_fetch_add_explicit(&share.table->solved, 1, memory_order_relaxed);
    if (share.pending && mode == share.mode && (verdict == 1 || verdict == 2))
        share_publish(share.key, (unsigned)verdict + 1);
    share.pending = 0;
    return verdict;
}

static void share_report(void) {
    if (share.stats)
        fprintf(stderr, "resident share: enabled=%d worker_solves=%u reused=%u published=%u\n",
                share.enabled, atomic_load(&share.table->solved),
                atomic_load(&share.table->reused), atomic_load(&share.table->published));
}
