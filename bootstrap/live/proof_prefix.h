// Private to one compiler child. A sequence of queries often shares the
// same declarations and assumptions. Save cursors only at token boundaries
// behind a non-symbol byte, never after a prefix of a generated name.
// A cursor is valid for exactly one unmodified context and the last key.
// No digests or answers are accepted here. The same dependency walk and
// full SHA-256 always run, including the new query's own logic and budget.
enum { PREFIX_LIMIT = 65536, PREFIX_STRIDE = 96 };
typedef struct { size_t raw, compiled, numbered, assigned; } ProofCursor;
static struct {
    size_t generation, count;
    unsigned char raw[PREFIX_LIMIT];
    ProofCursor blocks[PREFIX_LIMIT / PREFIX_STRIDE + 1];
} previous;

static int use_prefix(size_t n) {
    if (!n || n > PREFIX_LIMIT) {
        previous.count = 0;
        return 0;
    }
    static int enabled = -1;
    if (enabled < 0) {
        const char *setting = getenv("FIRE_LIVE_KEYS");
        enabled = setting && !strcmp(setting, "1");
    }
    return enabled;
}

static int prefix_query(Bytes *text, const Digest prefix, uint64_t mode,
                        const unsigned char *p, size_t n) {
    size_t start = 0, kept = 0;
    ProofCursor *blocks = previous.blocks;
    if (previous.generation == text_count) {
        while (kept < previous.count && blocks[kept].raw <= n) {
            size_t end = blocks[kept].raw;
            if (memcmp(previous.raw + start, p + start, end - start)) break;
            start = end;
            ++kept;
        }
    }
    previous.count = 0;
    // As in make_key, finish checking the question before changing any
    // first-use information. Unknown syntax must not affect a later key.
    size_t count = kept;
    for (size_t at = start; at < n;) {
        size_t end = at + PREFIX_STRIDE;
        if (end > n) end = n;
        while (end < n && symbol(p[end - 1])) ++end;
        if (!compile(text, p + at, end - at)) return 0;
        blocks[count++] = (ProofCursor){ .raw = end, .compiled = text->n };
        at = end;
    }
    start_question(prefix, mode);
    // The queue begins with all names in the reused prefix in first-use
    // order. No intervening command could rebind a name or change pinning.
    // Only their question stamp needs to advance. Later entries are stale.
    queue_count = kept ? blocks[kept - 1].assigned : 0;
    for (size_t q = 0; q < queue_count; ++q) names[queue[q]].seen = question;
    if (kept) stream.n = blocks[kept - 1].numbered;
    size_t at = 0;
    for (size_t k = kept; k < count; ++k) {
        number(text->at + at, blocks[k].compiled - at);
        at = blocks[k].compiled;
        blocks[k].numbered = stream.n;
        blocks[k].assigned = queue_count;
    }
    memcpy(previous.raw + start, p + start, n - start);
    previous.generation = text_count;
    // Every saved block consumes at least one full stride. Discard the
    // final short block, even if it ends in a delimiter, so repeated
    // single-byte extensions cannot accumulate extra cursors.
    size_t last = count > 1 ? blocks[count - 2].raw : 0;
    previous.count = count - (n - last < PREFIX_STRIDE || symbol(p[n - 1]));
    return 1;
}
