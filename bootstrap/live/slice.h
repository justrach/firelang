// Each compiled Text corresponds to one complete command of the growing
// bit-vector prefix. A generated nonrecursive define-fun is a conservative
// extension of its earlier declarations. Delay expansion until the query or
// a retained command refers to it. Never defer assumptions, facts, the
// prelude, or anything inside push/pop. We use the same closure as make_key:
// number() follows every generated symbol transitively, and pin() includes
// all symbols in unconditional commands. Keep both solver cursors independent.
typedef struct {
    uint32_t start, end, owner;
    unsigned loaded;
} SliceCommand;

static struct {
    SliceCommand *commands;
    size_t room, count, end, bytes, sent;
    unsigned char *buffer;
    uint64_t base, boundary, size;
    int keyed, enabled, report;
} slice;

// For a group of otherwise unobserved constants with identical declarations
// and unary facts, retain at least one witness. Every other constant could
// take its value. In particular, keep a separate witness for every distinct
// length, sort and bound. A name that becomes observable is declared before
// use with its own constraints, never substituted by the witness in a query.
// The generated name marker and four-byte index are a fixed-size field.
// An embedded zero after the rest of the text separates commands. Other
// zeroes are impossible in the raw syntax accepted by compile().
typedef struct { unsigned char shape[256]; size_t size; } SliceShape;

static int slice_part(SliceShape *out, uint32_t owner, size_t t) {
    Text entry = texts[t - 1];
    const unsigned char *p = context.at + entry.from;
    size_t n = entry.to - entry.from;
    if (n >= sizeof out->shape - out->size) return 0;
    const unsigned char *ref = memchr(p, 1, n);
    if (!ref || n - (size_t)(ref - p) < 5 || memcmp(ref + 1, &owner, sizeof owner) ||
        memchr(ref + 5, 1, n - (size_t)(ref + 5 - p))) return 0;
    memcpy(out->shape + out->size, p, n);
    memset(out->shape + out->size + (ref - p) + 1, 0, sizeof owner);
    out->size += n;
    out->shape[out->size++] = 0;
    return 1;
}

static void slice_witnesses(void) {
    SliceShape *slots = calloc(1024, sizeof *slots);
    if (!slots) return;
    for (uint32_t i = 0; i < name_count; i++) {
        Name *name = names + i;
        if (!name->constant || !name->def) continue;
        SliceShape key = { .size = 0 };
        if (!slice_part(&key, i, name->def)) continue;
        size_t f = name->facts;
        for (; f && slice_part(&key, i, f); f = texts[f - 1].next) {}
        if (f) continue;
        unsigned hash = 0;
        for (size_t j = 0; j < key.size; ++j) hash = hash * 31u + key.shape[j];
        SliceShape *slot = slots + (hash & 1023);
        if (slot->size != key.size || memcmp(key.shape, slot->shape, key.size)) {
            *slot = key;
            continue;
        }
        slice.commands[name->def - 1].owner = i + 1;
        for (f = name->facts; f; f = texts[f - 1].next)
            slice.commands[f - 1].owner = i + 1;
    }
    free(slots);
}

static int slice_index(const unsigned char *base, size_t through) {
    if (slice.end > through || through > TEXT_LIMIT || text_count > 65536) return 0;
    slice.commands = more(slice.commands, text_count, &slice.room, sizeof *slice.commands);
    size_t pos = slice.end;
    int initial = !slice.count;
    while (pos < through) {
        if (base[pos] == ' ' || base[pos] == '\n') { ++pos; continue; }
        if (base[pos] != '(' || slice.count >= text_count) return 0;
        size_t start = pos, depth = 0;
        do {
            if (pos == through) return 0;
            unsigned char c = base[pos++];
            if (c == '(') ++depth;
            if (c == ')') --depth;
        } while (depth);
        SliceCommand *cmd = slice.commands + slice.count;
        Text t = texts[slice.count++];
        *cmd = (SliceCommand){ (uint32_t)start, (uint32_t)pos, 0, 0 };
        // Only group the initial context. A new assertion might refine a
        // prior group. Reset and resume ordinary streaming in that case.
        if (!initial && pos - start >= 7 && !memcmp(base + start, "(assert", 7)) return 0;
        const char head[] = "(define-fun ";
        const size_t n = sizeof head - 1;
        if (t.to - t.from < n + 5 || memcmp(context.at + t.from, head, n) ||
            context.at[t.from + n] != 1) continue;
        uint32_t index;
        memcpy(&index, context.at + t.from + n + 1, sizeof index);
        if (index >= name_count || names[index].def != slice.count) return 0;
        cmd->owner = index + 1;
    }
    slice.end = pos;
    if (slice.count != text_count) return 0;
    if (initial) slice_witnesses();
    return 1;
}

// A failed parse, unknown command encoding or disabled proof cache always
// restarts *both* logics with the full prefix. A worker starts before the
// first local solve, so it inherits no solver cursor or staged command.
uint64_t fire_slice_begin(uint64_t *r, uint64_t mode) {
    if (!slice.enabled) return 0;
    const unsigned char *base = (const unsigned char *)(uintptr_t)r[150];
    if (!slice.keyed || !usable || context_sent != r[160] || r[144] > r[160] ||
        r[160] > r[151] || r[151] > TEXT_LIMIT - 256 || !slice_index(base, r[160])) {
        slice.enabled = 0;
        r[141] = r[161] = 0;
        return 0;
    }
    if (!slice.buffer) slice.buffer = malloc(TEXT_LIMIT + 32);
    if (!slice.buffer) { slice.enabled = 0; r[141] = r[161] = 0; return 0; }
    unsigned mask = mode == 154 ? 2 : 1;
    int reset = !r[mode == 154 ? 161 : 141];
    // smIv uses cell 144 to skip the BV-only prelude. Keep that initial
    // byte range intact. On later calls leave one byte before the cursor.
    size_t size = reset ? r[144] : 1;
    memcpy(slice.buffer, base, size);
    for (size_t i = 0; i < slice.count; ++i) {
        SliceCommand *c = slice.commands + i;
        if (reset) c->loaded &= ~mask;
        if (c->end <= r[144] || (c->loaded & mask)) continue;
        if (c->owner) {
            Name *name = names + c->owner - 1;
            if (!name->pinned && name->seen != question) continue;
        }
        size_t length = c->end - c->start;
        if (c->start < r[144] || size + length + 1 > r[160]) {
            slice.enabled = 0;
            r[141] = r[161] = 0;
            return 0;
        }
        memcpy(slice.buffer + size, base + c->start, length);
        size += length;
        slice.buffer[size++] = ' ';
        c->loaded |= mask;
    }
    size_t tail = r[151] - r[160];
    memcpy(slice.buffer + size, base + r[160], tail);
    slice.base = r[150]; slice.boundary = r[160]; slice.size = r[151];
    if (slice.report) {
        slice.bytes += r[160] - r[mode == 154 ? 161 : 141];
        slice.sent += size - (reset ? 0 : 1);
    }
    r[150] = (uintptr_t)slice.buffer;
    r[160] = size;
    r[151] = size + tail;
    if (!reset) r[mode == 154 ? 161 : 141] = 1;
    return 1;
}

uint64_t fire_slice_end(uint64_t *r, uint64_t mode) {
    r[150] = slice.base;
    r[160] = slice.boundary;
    r[151] = slice.size;
    if (r[mode == 154 ? 161 : 141]) r[mode == 154 ? 161 : 141] = r[160];
    return 0;
}
