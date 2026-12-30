// Cross-edit hints describe capacity only. A checker starts with an empty
// dictionary even after the previous request used every available slot.
static ProofRooms rooms_hint;
static unsigned rooms_mask;
static size_t rooms_bytes;

static size_t rooms_limit(size_t n,size_t lo,size_t hi) {
    return n>=lo && n<=hi && !(n&(n-1)) ? n : 0;
}
static ProofRooms rooms_bound(ProofRooms h) {
    return (ProofRooms){
        rooms_limit(h.table,4096,524288), rooms_limit(h.names,1024,262144),
        rooms_limit(h.texts,1024,131072), rooms_limit(h.context,1024,TEXT_LIMIT),
        rooms_limit(h.stream,1024,1048576), rooms_limit(h.queue,1024,65536)
    };
}
static int rooms_checker(void) {
    // Never touch the shared mapping in a ledger leaf or predictor.
    return !ledger_child && enabled && compiler_pid==getpid() && front;
}
static int rooms_empty(void) {
    return !table && !table_room && !names && !name_count && !name_room &&
        !texts && !text_count && !text_room && !context.at && !context.n &&
        !context.room && !stream.at && !stream.n && !stream.room && !queue &&
        !queue_count && !queue_room && !question && !context_sent;
}
// The open-addressed index uses zero as the vacant marker. The other
// buffers have zero logical length and are initialized on first append.
static void *rooms_allocate(unsigned bit,size_t n,size_t unit,size_t *room) {
    if (!n) return NULL;
    void *p=bit==1 ? calloc(n,unit) : malloc(n*unit);
    if (p) {
        *room=n;
        rooms_mask|=bit;
        rooms_bytes+=n*unit;
    }
    return p;
}
static void rooms_begin(void) {
    if (!rooms_checker() || !rooms_empty()) return;
    int saved=errno;
    ProofRooms h=rooms_bound(rooms_hint);
    table=rooms_allocate(1,h.table,sizeof *table,&table_room);
    names=rooms_allocate(2,h.names,sizeof *names,&name_room);
    texts=rooms_allocate(4,h.texts,sizeof *texts,&text_room);
    context.at=rooms_allocate(8,h.context,1,&context.room);
    stream.at=rooms_allocate(16,h.stream,1,&stream.room);
    queue=rooms_allocate(32,h.queue,sizeof *queue,&queue_room);
    errno=saved;
}
static void rooms_capture(void) {
    if (!rooms_checker()) return;
    front->rooms=(ProofRooms){table_room,name_room,text_room,
        context.room,stream.room,queue_room};
    front->rooms_mask=rooms_mask;
    front->rooms_bytes=rooms_bytes;
}
// Called by the controller only after a successful helper exit. The
// controller itself never allocates a proof dictionary from these values.
static void rooms_accept(void) {
    rooms_hint=rooms_bound(front->rooms);
    const char *v=getenv("FIRE_LIVE_ROOMS_STATS");
    if (v && !strcmp(v,"1"))
        fprintf(stderr,"resident rooms: mask=%u bytes=%zu table=%zu names=%zu texts=%zu context=%zu stream=%zu queue=%zu\n",
                front->rooms_mask,front->rooms_bytes,rooms_hint.table,rooms_hint.names,
                rooms_hint.texts,rooms_hint.context,rooms_hint.stream,rooms_hint.queue);
}
