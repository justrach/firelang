// Private to a single checked compiler child. A hash selects an old
// declaration. Exact source, reads, parser state and signature visibility
// decide whether the untyped arena can be replayed. No typed or proved
// state is restored here.
#include <stdio.h>
enum { SCAN_SLOTS = PARSE_STEPS * 2, SCAN_WORDS = 65536 };
static unsigned scan_index[SCAN_SLOTS], scan_hits, scan_shifted;
static uint64_t scan_words[SCAN_WORDS];

static size_t scan_hash(const unsigned char *source, size_t size, size_t offset) {
    uint32_t h = 0;
    for (size_t i = offset; i < size && i - offset < 32; ++i) h = h * 131 + source[i];
    return h % SCAN_SLOTS;
}

uint64_t fire_scan_init(uint64_t *r) {
    const char *flag = getenv("FIRE_LIVE_REPARSE");
    if (!parse_next || !flag || strcmp(flag, "1")) return 0;
    // Indexing is advisory. Hash collisions can only lose reuse.
    // This child starts with fresh static storage on each request.
    r[550] = (uintptr_t)parse_next->kind;
    const ParseSnapshot *s = parse_last;
    for (size_t i = 0; i < s->count; ++i) {
        const ParsePoint *p = s->points + i;
        if (!p->start.words) continue;
        size_t slot = scan_hash(s->source, s->size, p->start.offset);
        scan_index[slot] = (unsigned)i + 1;
    }
    return 0;
}

// The entry has no custom error IDs, type refinements, pending loops,
// extra declarations, generated checks, active bindings or matrix state.
// The zero-valued fields below must also be zero on exit.
static int scan_plain(const uint64_t *r) {
    if (r[4] == 1 || r[4] == 3 || r[6] || r[7] || r[110] || r[329] ||
        r[331] || r[334] || r[335] || r[336] || r[345] || r[365]) return 0;
    for (unsigned i = 53; i <= 65; ++i) if (i != 61 && r[i]) return 0;
    return 1;
}

static int scan_visible(const uint64_t *r, const unsigned char *source, const ParsePoint *p) {
    const ScanStart *a = &p->start;
    size_t start = r[r[50]];
    if (p->queries < a->queries || p->queries - a->queries > PARSE_QUERIES - parse_next->queries) return 0;
    for (size_t q = a->queries; q < p->queries; ++q) {
        ParseQuery item = parse_last->query[q];
        if (item.offset < a->offset || item.offset + item.bytes > p->read_to) return 0;
        item.offset = start + (item.offset - a->offset);
        if (item.offset + item.bytes > r[3]) return 0;
        unsigned hit = 0;
        for (size_t i = r[343]; i && i < PARSE_END; i += 5) {
            if (r[i+3] != item.bytes) continue;
            if (r[i+2] > r[3] || item.bytes > r[3] - r[i+2]) return 0;
            if (!memcmp(source + item.offset, source + r[i+2], item.bytes)) {
                hit = 1;
                break;
            }
        }
        if (hit != item.found) return 0;
        parse_next->query[parse_next->queries + q - a->queries] = item;
    }
    return 1;
}

// Only the allocation classes reached by an ordinary checked declaration
// are eligible. A record mask labels arena pointers, never scalar payloads.
// Offsets into source and pointers into the literal pool use different bases.
static int scan_relocate(const uint64_t *r, const ParsePoint *p) {
    const ParseSnapshot *s = parse_last;
    const ScanStart *a = &p->start;
    size_t n = p->words - a->words;
    if (n > SCAN_WORDS || n < 24 || p->link != a->words + 7 || n > PARSE_WORDS - r[1]) return 0;
    if (p->literals < a->literals || p->literals - a->literals > INPUT_LIMIT - parse_used) return 0;
    memcpy(scan_words, s->arena + a->words, n * sizeof *scan_words);
    size_t start = r[r[50]];
    for (size_t i = 0; i < n;) {
        uint64_t *w = scan_words + i;
        unsigned width = s->kind[a->words + i], mask = 0;
        if (width > n-i) return 0;
        switch (width) {
        case 24: // D. The old successor belongs to a different edit.
            if (i || w[0] < 1 || w[0] > 3 || w[10] || w[11] || w[12] || w[13] || w[14] ||
                w[19] || w[20] || w[21] || w[23] ||
                w[17] != a->offset || w[9] < a->offset || w[9] > p->read_to) return 0;
            w[7] = 0;
            w[9] = start + (w[9] - a->offset);
            w[17] = start;
            mask = 0x76 | (1u << 16) | (1u << 22);
            break;
        case 14: // Expression, including loop induction references.
            if ((w[0] > 49 && w[0] != 126) || w[6] || w[7] || w[12] || w[13]) return 0;
            mask = 0x3e;
            if (w[0] == 24) mask |= 0x300;
            if (w[0] == 126) {
                size_t literal = w[11] - (uintptr_t)parse_bytes;
                if (literal < a->literals || literal >= p->literals || w[8] >= p->literals - literal) return 0;
                w[11] = (uintptr_t)parse_bytes + parse_used + (literal - a->literals);
            } else if (w[11]) return 0;
            break;
        case 8: // Plain parameter.
            if (w[3] || w[4] || w[5] || w[6] || w[7]) return 0;
            mask = 5;
            break;
        case 5: // Built-in error or catch record.
            if (w[0] > 13) return 0;
            mask = 0x16;
            break;
        case 4: mask = 15; break; // Destructuring names.
        case 3: // Token, including a synthetic token with a literal value.
            if (w[0] < a->offset || w[0] > p->read_to || w[1] > p->read_to - w[0]) return 0;
            w[0] = start + (w[0] - a->offset);
            break;
        case 2: mask = 3; break; // Local binding chain.
        default: return 0;
        }
        for (; mask; mask &= mask-1) {
            unsigned bit = (unsigned)__builtin_ctz(mask);
            size_t v = w[bit];
            if (!v) continue;
            if (v >= a->words && v < p->words) w[bit] = r[1] + v - a->words;
            else if (v == a->token) w[bit] = r[50];
            else {
                // Interpolation's preinstalled tokens are independent of
                // the declaration and have fixed addresses for this session.
                unsigned k = 346;
                while (k <= 351 && (r[k] != v || p->statements[k-329] != v)) ++k;
                if (k > 351) return 0;
            }
        }
        i += width;
    }
    return 1;
}

uint64_t fire_scan_replay(uint64_t *r, size_t link) {
    ParseSnapshot *next = parse_next, *s = parse_last;
    if (!next || next->count == PARSE_STEPS || r[1] > PARSE_WORDS ||
        next->queries > PARSE_QUERIES || parse_used > INPUT_LIMIT) return 0;
    ScanStart *in = &next->points[next->count].start;
    in->words = 0;
    size_t token = r[50], start = r[token];
    if (!scan_plain(r) || start >= r[3] || r[52] || r[token+2] != 1) return 0;
    *in = (ScanStart){start, token, r[1], parse_used, next->queries, r[71], r[72], r[344]};
    const unsigned char *source = (const unsigned char *)(uintptr_t)r[2];
    unsigned id = scan_index[scan_hash(source, r[3], start)];
    if (!id) return 0;
    const ParsePoint *p = &s->points[id-1];
    const ScanStart *a = &p->start;
    if (p->read_to <= a->offset || a->offset >= s->size || a->token + 2 >= a->words ||
        a->high != p->parser[71-50] || in->high != a->high || in->mode != a->mode ||
        r[token+1] != s->arena[a->token+1] || r[token+2] != s->arena[a->token+2]) return 0;
    size_t length = p->read_to - a->offset;
    if (p->read_to > s->size) {
        if (s->size - a->offset != r[3] - start) return 0;
        length = s->size - a->offset;
    }
    if (length > r[3]-start || memcmp(source+start, s->source+a->offset, length)) return 0;
    // pX restores max(incoming depth, local depth). If the old incoming
    // depth hid a smaller local one, only an equal or larger input is safe.
    size_t depth = p->parser[72-50];
    if (depth == a->depth && r[72] < depth) return 0;
    if (p->parser[0] < a->words || p->parser[0] + 2 >= p->words ||
        !scan_visible(r, source, p) || !scan_relocate(r, p)) return 0;
    size_t n = p->words - a->words, bytes = p->literals - a->literals;
    memcpy(r + r[1], scan_words, n * sizeof *r);
    memcpy(next->kind + r[1], s->kind + a->words, n);
    memcpy(parse_bytes + parse_used, s->literals + a->literals, bytes);
    parse_used += bytes;
    next->queries += p->queries - a->queries;
    r[link] = r[1];
    r[50] = r[1] + p->parser[0] - a->words;
    r[51] = start + p->parser[1] - a->offset;
    r[52] = p->parser[2];
    if (depth > r[72]) r[72] = depth;
    r[344] = p->statements[344-329];
    if (r[500] < start + p->read_to - a->offset) r[500] = start + p->read_to - a->offset;
    r[1] += n;
    ++scan_hits;
    if (start != a->offset || in->words != a->words) ++scan_shifted;
    return r[link]+7;
}
