// A template is the exact bytes emitted by ad0, with decimal variable
// identifiers replaced by holes. The key covers the entire pure syntax
// tree. Variable and let names are *inputs* at replay time, so shifting an
// arena address does not invalidate arithmetic or capture an old binding.
// Never cache a call, a stateful term, or a reference to the SMT context.
enum { TERM_SLOTS = 16384, TERM_TEXT = 4096, TERM_KEY = 2048, TERM_IDS = 128 };
typedef struct {
    uint32_t used, slot[TERM_SLOTS], local_hits;
    unsigned char pool[8 * 1024 * 1024];
} TermTable;
static TermTable *term_last, *term_next;
static int term_fast, term_stats;
static struct {
    size_t cursor, size, names, index;
    unsigned char key[TERM_KEY];
    uint64_t id[TERM_IDS];
} term;

static void terms_init(void) {
    const char *enable = getenv("FIRE_LIVE_TERMS");
    const char *stats = getenv("FIRE_LIVE_TERM_STATS");
    term_fast = enable && !strcmp(enable, "1");
    term_stats = stats && !strcmp(stats, "1");
    TermTable *pair = live_shared(2 * sizeof *pair);
    if (pair) { term_last = pair; term_next = pair + 1; }
}
static void terms_reset(void) {
    if (!term_next) return;
    term_next->used = 1;
    term_next->local_hits = 0;
    memset(term_next->slot, 0, sizeof term_next->slot);
}
static void terms_accept(void) {
    if (term_stats && term_fast && term_next)
        fprintf(stderr, "resident terms: local=%u\n", term_next->local_hits);
    TermTable *old = term_last;
    term_last = term_next;
    term_next = old;
}

static int term_name(uint64_t id) {
    if (term.names == TERM_IDS) return 0;
    term.id[term.names++] = id;
    return 1;
}

// Preorder is unambiguous because each tag has a fixed arity. Include the
// left operand type and the final modulus hint used by smOp. Only literal
// spellings wholly inside the current source are eligible (or inline u64).
static int term_tree(const uint64_t *r, size_t e, unsigned depth) {
    if (!e || e >= 8388608 - 13 || depth > 64 || term.size + 16 > TERM_KEY) return 0;
    uint64_t tag = r[e], ty = r[e+6], left = r[e+2];
    if (tag > 23 || ty > 3) return 0;
    term.key[term.size++] = (unsigned char)tag;
    term.key[term.size++] = (unsigned char)ty;
    if (tag == 1) {
        size_t t = r[e+1];
        if (!t || t >= 8388608 - 2) return 0;
        size_t pos = r[t], n = r[t+1];
        if (n > 255 || n > TERM_KEY - term.size - 1) return 0;
        term.key[term.size++] = (unsigned char)n;
        if (n) {
            if (pos >= r[3] || n > r[3] - pos) return 0;
            const unsigned char *p = (const unsigned char *)(uintptr_t)r[2] + pos;
            if (*p == 39) return 0;
            memcpy(term.key + term.size, p, n);
            term.size += n;
        } else {
            memcpy(term.key + term.size, r+t+2, 8);
            term.size += 8;
        }
        return 1;
    }
    if (tag == 2 || tag == 3) return 1;
    if (tag == 5) {
        // aD -> Zz: a renamed use wins, then the let or parameter rename.
        if (r[e+13]) return term_name(r[e+13]);
        size_t a = r[e+7];
        if (!a || a >= 8388608 - 13) return 0;
        uint64_t b = r[a] == 7 ? r[a+13] : r[a+3];
        return term_name(b ? b : a);
    }
    if (tag < 7) return 0;
    if (tag == 7 && !term_name(e)) return 0;
    if (tag == 14) {
        if (r[e+8] > 2) return 0;
        term.key[term.size++] = (unsigned char)r[e+8];
    }
    return term_tree(r, left, depth+1) &&
           (tag == 9 || term_tree(r, r[e+3], depth+1)) &&
           (tag != 8 || term_tree(r, r[e+4], depth+1));
}

static size_t term_decimal(unsigned char *buf, uint64_t n) {
    size_t i = 0;
    do { buf[i++] = '0' + n % 10; n /= 10; } while (n);
    for (size_t j = 0; j < i/2; ++j) {
        unsigned char a = buf[j];
        buf[j] = buf[i-j-1];
        buf[i-j-1] = a;
    }
    return i;
}

static void term_record(const unsigned char *body, uint32_t n) {
    size_t size = 8 + term.size + n;
    if (size > sizeof term_next->pool - term_next->used) return;
    uint32_t key_size = (uint32_t)term.size;
    unsigned char *p = term_next->pool + term_next->used;
    term_next->slot[term.index] = term_next->used;
    memcpy(p, &key_size, 4);
    memcpy(p+4, &n, 4);
    memcpy(p+8, term.key, term.size);
    memcpy(p+8+term.size, body, n);
    term_next->used += size;
}

// The published bank always takes priority. Only the main compiler may
// look in the unpublished bank. Its slots contain complete validated
// templates from earlier terms in this request, never a current scratch
// record, unverified query, solver answer or entry written by a worker.
static const unsigned char *term_match(const TermTable *table, uint32_t *n) {
    uint32_t off = table->slot[term.index];
    if (!off) return NULL;
    const unsigned char *p = table->pool + off;
    uint32_t key_size;
    memcpy(&key_size, p, 4);
    if (key_size != term.size || memcmp(p+8, term.key, term.size)) return NULL;
    memcpy(n, p+4, 4);
    return p + 8 + term.size;
}

// Only compound terms ending in a2(")") enter here. All speculative text
// is written to scratch, with the original smRe limit checked before copy.
uint64_t fire_term_get(uint64_t *r, size_t e) {
    // Enable the batched emitter after the first compound term. This cell
    // is private to the current child and inherited only by its workers.
    if (term_fast) r[522] = 1;
    if (!term_last || r[e] > 23) return 0;
    term.size = term.names = 0;
    if (!term_tree(r, e, 0)) return 0;
    uint32_t hash = 2166136261u;
    for (size_t i = 0; i < term.size; ++i) hash = (hash ^ term.key[i]) * 16777619u;
    term.index = hash % TERM_SLOTS;
    term.cursor = r[151];
    uint32_t n;
    const unsigned char *p = term_match(term_last, &n);
    int local = !p;
    if (!p && term_fast) p = term_match(term_next, &n);
    if (!p) return 2;
    unsigned char out[TERM_TEXT + TERM_IDS * 20];
    size_t used = 0, name = 0;
    for (size_t i = 0; i < n; ++i) {
        if (p[i]) out[used++] = p[i];
        else if (name < term.names) used += term_decimal(out+used, term.id[name++]);
        else return 0;
    }
    if (name != term.names || r[151] > 8388608 - used) return 0;
    memcpy((unsigned char *)(uintptr_t)r[150] + r[151], out, used);
    r[151] += used;
    if (local) {
        // Match ordinary save order and pool accounting even on a hit.
        // The source template ends before the next free byte in this bank.
        ++term_next->local_hits;
        term_record(p, n);
    } else {
        ++front->proved;
        if (!term_next->slot[term.index]) term_record(p, n);
    }
    return 1;
}

// Verify the exact sequence of names against Fire's emitter before
// accepting a template. In particular, "bv12" is a numeral, not a name.
uint64_t fire_term_save(const uint64_t *r) {
    size_t n = r[151] - term.cursor;
    if (!n || n > TERM_TEXT) return 0;
    const unsigned char *p = (const unsigned char *)(uintptr_t)r[150] + term.cursor;
    unsigned char body[TERM_TEXT], digits[20];
    size_t used = 0, name = 0;
    for (size_t i = 0; i < n; ++i) {
        if (!p[i]) return 0;
        body[used++] = p[i];
        if (p[i] != 'v' || !i || (p[i-1] != ' ' && p[i-1] != '(')) continue;
        if (name == term.names) return 0;
        size_t k = term_decimal(digits, term.id[name++]);
        if (i+k+1 >= n || memcmp(p+i+1, digits, k)) return 0;
        i += k;
        if (p[i+1] != ' ' && p[i+1] != ')') return 0;
        body[used++] = 0;
    }
    if (name == term.names && p[n-1] == ')') term_record(body, (uint32_t)used);
    return 0;
}

// Batch proof-buffer writes. The same 8 MiB limit applies in workers.
// A zero return asks Fire to issue the regular source-position diagnostic.
// a2 returns the first byte of the last segment, including the empty
// segment after a trailing tilde. smN and aV return the last ASCII digit.
uint64_t fire_term_text(uint64_t *r, const unsigned char *s) {
    static const unsigned char word[] = "(_ BitVec 64)";
    unsigned char *buf = (unsigned char *)(uintptr_t)r[150];
    size_t pos = r[151], segment = pos;
    for (; *s; ++s) {
        if (*s == '~') {
            if (pos > 8388608 - (sizeof word - 1)) return 0;
            memcpy(buf + pos, word, sizeof word - 1);
            pos += sizeof word - 1;
            segment = pos;
        } else {
            if (pos >= 8388608) return 0;
            buf[pos++] = *s;
        }
    }
    r[151] = pos;
    return (uintptr_t)(buf + segment);
}

uint64_t fire_term_number(uint64_t *r, const unsigned char *prefix, uint64_t n) {
    if (prefix && !fire_term_text(r, prefix)) return 0;
    unsigned char digits[20];
    size_t size = term_decimal(digits, n);
    if (r[151] > 8388608 - size) return 0;
    memcpy((unsigned char *)(uintptr_t)r[150] + r[151], digits, size);
    r[151] += size;
    return digits[size-1];
}
