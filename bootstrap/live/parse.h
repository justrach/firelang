// At each AH boundary the parser appends arena records. The only change
// to the previous records is the link pointing to the appended declaration.
// A checkpoint therefore needs the cursor, that link, and the parser globals.
// The arena itself can be copied just once, before type checking mutates it.
// Resource limits affect reuse only. The ordinary parser handles the suffix.
enum {
    PARSE_SLAB = 1048576 + 131072, PARSE_WORDS = 4 * 1024 * 1024,
    PARSE_ST = 8380000, PARSE_END = 8388608, PARSE_STEPS = 4096,
    SCAN_STRIDE = 4096, SCAN_STEPS = INPUT_LIMIT / SCAN_STRIDE + 1, PARSE_QUERIES = 4096
};
typedef struct {
    size_t offset, read_to, names;
} ScanPoint;

typedef struct {
    uint32_t offset, bytes, found;
} ParseQuery;

typedef struct {
    size_t words, link, read_to, literals, queries;
    uint64_t parser[73 - 50], statements[366 - 329];
} ParsePoint;

typedef struct {
    size_t count, size, scans, queries;
    ScanPoint scan[SCAN_STEPS];
    ParseQuery query[PARSE_QUERIES];
    ParsePoint points[PARSE_STEPS];
    uint64_t arena[PARSE_WORDS], names[PARSE_END - PARSE_ST];
    unsigned char source[PARSE_SLAB], literals[INPUT_LIMIT];
} ParseSnapshot;

static ParseSnapshot *parse_last, *parse_next;
// This workspace is private to each compiler child. Replaying a prefix
// restores the pointed-to bytes, never a pointer into another child's heap.
static unsigned char parse_bytes[INPUT_LIMIT];
static size_t parse_used, parse_link, parse_common;

// Track reads and observe EOF in the same operation as the byte lookup.
uint64_t fire_parse_src(uint64_t *r, size_t a) {
    if (r[500] && a >= r[500] && a <= PARSE_SLAB) r[500] = a+1;
    return a < r[3] ? ((const unsigned char *)(uintptr_t)r[2])[a] : 0;
}

static void parse_init(void) {
    ParseSnapshot *pair = live_shared(2 * sizeof *pair);
    if (pair) { parse_last = pair; parse_next = pair + 1; }
}

static void parse_reset(void) {
    if (parse_next) parse_next->count = parse_next->scans = parse_next->queries = 0;
}

static void parse_accept(void) {
    ParseSnapshot *old = parse_last;
    parse_last = parse_next;
    parse_next = old;
}

uint64_t fire_parse_literal(uint64_t bytes) {
    if (!parse_next || parse_used > INPUT_LIMIT || bytes > INPUT_LIMIT - parse_used) {
        parse_used = INPUT_LIMIT + 1;
        return 0;
    }
    unsigned char *ptr = parse_bytes + parse_used;
    parse_used += bytes;
    return (uintptr_t)ptr;
}

// stFinds rewinds its token arena on every iteration. Its only persistent
// output is the descending name list in cell 343. Restore only the entries
// whose whole scan (including stFo's signature lookahead) still matches.
uint64_t fire_parse_scan(uint64_t *r, size_t offset) {
    ParseSnapshot *s = parse_last, *next = parse_next;
    if (!next) { r[501] = PARSE_SLAB; return offset; }
    if (!offset) {
        const unsigned char *source = (const unsigned char *)(uintptr_t)r[2];
        r[500] = 1;
        if (s->count) {
            while (parse_common < r[3] && parse_common < s->size &&
                   source[parse_common] == s->source[parse_common]) ++parse_common;
            size_t n = s->scans;
            while (n && s->scan[n-1].read_to > parse_common) --n;
            if (n) {
                const ScanPoint *p = s->scan + n - 1;
                offset = p->offset;
                r[500] = p->read_to;
                r[343] = p->names;
                if (p->names) memcpy(r + p->names, s->names + (p->names - PARSE_ST),
                                     (PARSE_END - p->names) * sizeof *r);
                memcpy(next->scan, s->scan, n * sizeof *p);
                next->scans = n;
            }
        }
    } else if (next->scans < SCAN_STEPS) {
        next->scan[next->scans++] = (ScanPoint){offset, r[500], r[343]};
    }
    r[501] = offset + SCAN_STRIDE;
    return offset;
}

// A later ByteBuf signature can change how an earlier statement parses.
// Remember the name spans used by stCh, including failed searches. A token
// in the low arena cannot be identical to any of the high-arena name tokens,
// so stK compares only nonempty names by their text.
uint64_t fire_parse_name(uint64_t *r, size_t token, uint64_t found) {
    ParseSnapshot *s = parse_next;
    if (!s || !r[500]) return 0;
    if (s->queries < PARSE_QUERIES && token >= 1024 && token < r[1] - 1) {
        size_t offset = r[token], bytes = r[token + 1];
        if (!bytes) return 0;
        if (offset <= PARSE_SLAB && bytes <= PARSE_SLAB - offset &&
            (offset + bytes <= r[3] || offset >= r[71])) {
            if (offset + bytes <= r[3] && offset + bytes > r[500]) r[500] = offset + bytes;
            s->query[s->queries++] = (ParseQuery){offset, bytes, found};
            return 0;
        }
    }
    s->queries = PARSE_QUERIES + 1; // no further checkpoints in this edit
    return 0;
}

static size_t parse_matching_queries(const uint64_t *r, const unsigned char *source, size_t n) {
    for (size_t q = 0; q < n; ++q) {
        const ParseQuery *name = parse_last->query + q;
        uint32_t found = 0;
        for (size_t i = r[343]; i && i < PARSE_END; i += 5) {
            if (r[i+3] != name->bytes) continue;
            if (r[i+2] > r[3] || name->bytes > r[3] - r[i+2]) return q;
            if (!memcmp(source + r[i+2], parse_last->source + name->offset, name->bytes)) {
                found = 1;
                break;
            }
        }
        if (found != name->found) return q;
    }
    return n;
}

static size_t parse_resume(uint64_t *r, unsigned char *source, size_t link) {
    ParseSnapshot *s = parse_last;
    if (!s->count || !parse_common) return link;
    size_t common = parse_common;
    size_t n = s->count;
    int identical = common == r[3] && common == s->size;
    size_t matched = s->points[n-1].queries;
    if (!identical) matched = parse_matching_queries(r, source, matched);
    while (n) {
        const ParsePoint *p = &s->points[n - 1];
        size_t high = p->parser[71 - 50];
        // Observing EOF requires an identical input. The parser also
        // reserves space for generated names above the new source end.
        if ((p->read_to <= common || identical) && p->queries <= matched &&
            high > r[61] && high <= PARSE_SLAB) {
            size_t names = r[343];
            memcpy(r + 1024, s->arena + 1024, (p->words - 1024) * sizeof *r);
            memcpy(r + 50, p->parser, sizeof p->parser);
            memcpy(r + 329, p->statements, sizeof p->statements);
            r[1] = p->words;
            r[61] = r[3] + 1;
            r[343] = names;
            r[500] = p->read_to;
            r[p->link] = 0;
            memcpy(source + high, s->source + high, PARSE_SLAB - high);
            memcpy(parse_bytes, s->literals, p->literals);
            parse_used = p->literals;
            memcpy(parse_next->points, s->points, n * sizeof *p);
            memcpy(parse_next->query, s->query, p->queries * sizeof *s->query);
            parse_next->queries = p->queries;
            parse_next->count = front->parsed = n;
            return p->link;
        }
        --n;
    }
    return link;
}

uint64_t fire_parse_step(uint64_t *r, size_t link) {
    r[501] = 0;
    if (!parse_next) return link;
    unsigned char *source = (unsigned char *)(uintptr_t)r[2];
    ParseSnapshot *s = parse_next;
    size_t token = r[50];
    if (!parse_link) {
        // Initial lookahead predates the call, the rest is tracked by src.
        r[500] = r[token] + r[token + 1] + 1;
        link = parse_resume(r, source, link);
    } else if (s->count < PARSE_STEPS && s->queries <= PARSE_QUERIES &&
               link >= 1024 && link < r[1] &&
               r[1] <= PARSE_WORDS && r[71] <= PARSE_SLAB && parse_used <= INPUT_LIMIT &&
               !r[62] && !r[110] && !r[329] && link != parse_link) {
        // whFr names depend on the source end. erIa appends to the
        // custom error list in cell 110, mutating earlier arena records.
        // checks emits a warning and keeps heap-backed text.
        ParsePoint *p = &s->points[s->count++];
        p->words = r[1];
        p->link = link;
        p->read_to = r[500];
        p->literals = parse_used;
        p->queries = s->queries;
        memcpy(p->parser, r + 50, sizeof p->parser);
        memcpy(p->statements, r + 329, sizeof p->statements);
    }
    parse_link = link;
    if (r[r[50] + 2] == 0) {
        r[500] = 0;
        if (s->count) {
            const ParsePoint *last = &s->points[s->count - 1];
            size_t high = last->parser[71 - 50];
            s->size = r[3];
            memcpy(s->source, source, s->size);
            memcpy(s->source + high, source + high, PARSE_SLAB - high);
            memcpy(s->literals, parse_bytes, last->literals);
            memcpy(s->arena + 1024, r + 1024, (last->words - 1024) * sizeof *r);
            memcpy(s->names, r + PARSE_ST, sizeof s->names);
        }
    }
    return link;
}
