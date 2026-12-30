// One fresh shared queue per prepared pool. The sole producer publishes
// only solver jobs, in increasing row order, after the ordinary issue store.
// Each immutable dense entry may be claimed once. No pipe byte is a row,
// answer or permission to bypass the original row and context checks.
enum { DISPATCH_LEAVES = 15 };
typedef struct {
    atomic_uint posted, claimed, emitted, consumed, sleepers;
    uint32_t ids[Q_SLOTS];
} Dispatch;

static void dispatch_init(Dispatch *d) {
    atomic_init(&d->posted,0);
    atomic_init(&d->claimed,0);
    atomic_init(&d->emitted,0);
    atomic_init(&d->consumed,0);
    atomic_init(&d->sleepers,0);
}

// The publish / sleepers check and register / recheck pairs must have a
// common order. Leave the C atomic operations sequentially consistent.
// The pipe is private to this producer and at most DISPATCH_LEAVES readers.
static int dispatch_send(Dispatch *d,int fd,unsigned id) {
    unsigned n=atomic_load(&d->posted);
    if (n>=Q_SLOTS || id>=Q_SLOTS || (n && d->ids[n-1]>=id)) return 0;
    d->ids[n]=id;
    atomic_store(&d->posted,n+1);
    if (!atomic_load(&d->sleepers)) return 1;

    // At most one outstanding hint per reader is needed in aggregate.
    // An old hint is as useful as a new one. A reader that has taken it
    // but not yet acknowledged it will recheck posted before blocking.
    unsigned sent=atomic_load(&d->emitted),used=atomic_load(&d->consumed);
    if (sent>n || used>sent || sent-used>DISPATCH_LEAVES) return 0;
    if (sent-used==DISPATCH_LEAVES) return 1;
    unsigned char hint=1;
    atomic_store(&d->emitted,sent+1);
    ssize_t wrote;
    do wrote=write(fd,&hint,1); while (wrote<0 && errno==EINTR);
    if (wrote==1) return 1;
    // The producer must stop on error. A reader might already have the
    // posted job, so a failed wake cannot roll back publication.
    atomic_store(&d->emitted,sent);
    return 0;
}

// 1 = claimed, 0 = no published job, -1 = inconsistent queue.
static int dispatch_claim(Dispatch *d,uint32_t *id) {
    unsigned next=atomic_load(&d->claimed);
    for (;;) {
        unsigned end=atomic_load(&d->posted);
        if (end>Q_SLOTS || next>end) return -1;
        if (next==end) return 0;
        if (!atomic_compare_exchange_strong(&d->claimed,&next,next+1)) continue;
        uint32_t row=d->ids[next];
        if (row>=Q_SLOTS || (next && d->ids[next-1]>=row)) return -1;
        *id=row;
        return 1;
    }
}

static int dispatch_take(Dispatch *d,int fd,uint32_t *id) {
    for (;;) {
        int got=dispatch_claim(d,id);
        if (got) return got==1;
        unsigned prior=atomic_fetch_add(&d->sleepers,1);
        if (prior>=DISPATCH_LEAVES) {
            atomic_fetch_sub(&d->sleepers,1);
            return 0;
        }
        got=dispatch_claim(d,id);
        if (got) {
            atomic_fetch_sub(&d->sleepers,1);
            return got==1;
        }
        unsigned char hint;
        ssize_t count;
        do count=read(fd,&hint,1); while (count<0 && errno==EINTR);
        if (count==1 && hint==1) {
            unsigned used=atomic_load(&d->consumed);
            do {
                unsigned sent=atomic_load(&d->emitted);
                if (used>=sent || sent>Q_SLOTS) {
                    atomic_fetch_sub(&d->sleepers,1);
                    return 0;
                }
            } while (!atomic_compare_exchange_strong(&d->consumed,&used,used+1));
            atomic_fetch_sub(&d->sleepers,1);
            continue;
        }
        atomic_fetch_sub(&d->sleepers,1);
        // A writer may exit after publication but before notification.
        // Drain a real job on EOF, then stop once the queue is empty.
        if (count==0) return dispatch_claim(d,id)==1;
        return 0;
    }
}
