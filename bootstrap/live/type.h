// Memoize only tE on closed scalar expression trees. Declaration checks,
// contracts, ownership, recursion checks, proof construction and registration
// still see the current arena. The admissible fragment has no effects, mutable
// parameters, error handlers, loops or partial callees. Its only external
// type inputs are the freshly resolved signatures of ordinary pure functions.
// A hash selects a candidate. Reuse requires exact equality of the source,
// tree layout, parameter scope, annotations and signatures. All references
// are declaration-relative or rebound to the current callee on replay.
enum { TYPE_SLOTS = 4096, TYPE_WORDS = 2 * 1024 * 1024, TYPE_NODES = 4096 };
typedef struct { uint32_t start, length; } TypeEntry;
typedef struct {
    TypeEntry slots[TYPE_SLOTS];
    uint32_t used, data[TYPE_WORDS];
} TypeBank;

static TypeBank *type_last, *type_next;
static void type_init(void) {
    TypeBank *pair = live_shared(2 * sizeof *pair);
    if (pair) { type_last = pair; type_next = pair + 1; }
}
static void type_reset(void) {
    if (!type_next) return;
    type_next->used = 0;
    memset(type_next->slots, 0, sizeof type_next->slots);
}
static void type_accept(void) {
    TypeBank *old = type_last;
    type_last = type_next;
    type_next = old;
}

// Private scratch in the request child. No partial record is published.
typedef struct { uint32_t at, op, callee; } TypeNode;
static struct {
    size_t d, begin, end, cursor, nodes, call, marks, length, slot;
    TypeNode tree[TYPE_NODES];
    uint32_t key[16 * TYPE_NODES];
} type_work;

static int type_word(uint64_t n) {
    if (type_work.length == 16 * TYPE_NODES || n > UINT32_MAX) return 0;
    type_work.key[type_work.length++] = (uint32_t)n;
    return 1;
}

static int type_token(const uint64_t *r, size_t t) {
    return t >= 1024 && t <= r[1] - 3 && r[t] >= type_work.begin &&
           r[t] < type_work.end && r[t+1] && r[t+1] <= type_work.end - r[t] &&
           type_word(r[t] - type_work.begin) && type_word(r[t+1]);
}

// For the current declaration also check tyPs's completed binding chain.
// For callees tA reads only arity and the ordered parameter types.
static int type_signature(const uint64_t *r, size_t d, size_t scope) {
    if (d < 1024 || d > r[1] - 24 || !r[d] || r[d] > (d == type_work.d ? 3u : 1u) ||
        !r[d+3] || r[d+3] > 3 || r[d+8] > 32 || r[d+11] >= 2 || r[d+13] ||
        r[d+15] || r[d+16] || r[d+19] || r[d+20] != 4 || r[d+22] || r[d+23] ||
        !type_word(r[d]) || !type_word(r[d+3]) || !type_word(r[d+8])) return 0;
    size_t p = r[d+2], prev = 0;
    for (size_t i = 0; i < r[d+8]; ++i) {
        if (p <= d || p > r[1] - 8 || !r[p+1] || r[p+1] > 3 || !type_word(r[p+1])) return 0;
        if (d == type_work.d && (r[p+5] != prev || !type_word(p-d) || !type_token(r, r[p]))) return 0;
        prev = p;
        p = r[p+2];
    }
    return !p && (d != type_work.d || prev == scope);
}

static int type_tree(const uint64_t *r, size_t e, unsigned depth, int arg) {
    if (e <= type_work.d || e > r[1] - 14 || depth > 512 || type_work.nodes == TYPE_NODES) return 0;
    size_t op = r[e];
    if (!op || op == 4 || op > 23 || (!arg && r[e+5]) || r[e+6] || r[e+7] ||
        r[e+8] > (op == 7 ? 3u : 0u) || r[e+9] > (op == 8 ? 1u : 0u) ||
        r[e+10] || r[e+11] || r[e+12] || r[e+13]) return 0;
    if (!type_word(e - type_work.d) || !type_word(op) || !type_token(r, r[e+1]) ||
        !type_word(r[e+8]) || !type_word(r[e+9])) return 0;
    type_work.tree[type_work.nodes++] = (TypeNode){ (uint32_t)e, (uint32_t)op, 0 };
    if (op == 6) {
        unsigned n = 0;
        for (size_t a = r[e+2]; a; a = r[a+5])
            if (++n > 32 || !type_tree(r, a, depth+1, 1)) return 0;
        return !r[e+3] && !r[e+4] && type_word(0); // argument list terminator
    }
    if (op == 8) type_work.marks += 6;
    int children = op <= 5 ? 0 : op == 9 ? 1 : op == 8 ? 3 : 2;
    for (int i = 0; i < 3; ++i) {
        size_t child = r[e+2+i];
        if (i < children ? !type_tree(r, child, depth+1, 0) : child != 0) return 0;
    }
    return 1;
}

static size_t type_call(void) {
    while (type_work.call < type_work.nodes) {
        TypeNode *n = &type_work.tree[type_work.call++];
        if (n->op == 6) return n->at;
    }
    return 0;
}

uint64_t fire_type_start(const uint64_t *r, uint64_t d, uint64_t scope) {
    type_work.length = 0;
    if (!type_next || (r[4] & 1) || r[102] || r[332] || r[339] || d < 1024 || d > r[1] - 24) return 0;
    type_work.d = d;
    type_work.cursor = r[1];
    type_work.begin = r[d+17];
    type_work.end = r[d+9];
    type_work.nodes = type_work.call = type_work.marks = 0;
    if (type_work.begin >= type_work.end || type_work.end > r[3]) return 0;
    size_t bytes = type_work.end - type_work.begin;
    if (bytes > sizeof type_work.key - 4) return 0;
    type_word(bytes);
    type_work.length += (bytes + 3) / 4;
    type_work.key[type_work.length-1] = 0;
    memcpy(type_work.key+1, (const unsigned char *)(uintptr_t)r[2] + type_work.begin, bytes);
    if (!type_signature(r, d, scope) || !type_tree(r, r[d+6], 0, 0) ||
        type_work.marks > 8380000 - r[1]) {
        type_work.length = 0;
        return 0;
    }
    return type_call();
}

uint64_t fire_type_dep(const uint64_t *r, uint64_t d) {
    if (d == type_work.d || !type_signature(r, d, 0)) {
        type_work.length = 0;
        return 0;
    }
    type_work.tree[type_work.call-1].callee = (uint32_t)d;
    return type_call();
}

static void type_publish(const uint32_t *patch) {
    size_t key = type_work.length, words = 1 + type_work.nodes * 3;
    if (key + words > TYPE_WORDS - type_next->used) return;
    uint32_t start = type_next->used;
    memcpy(type_next->data + start, type_work.key, key * sizeof *patch);
    memcpy(type_next->data + start + key, patch, words * sizeof *patch);
    type_next->used += key + words;
    type_next->slots[type_work.slot] = (TypeEntry){ start, (uint32_t)key };
}

uint64_t fire_type_lookup(uint64_t *r) {
    if (!type_work.length) return 0;
    uint32_t hash = 0;
    for (size_t i = 0; i < type_work.length; ++i) hash = (hash ^ type_work.key[i]) * 16777619u;
    type_work.slot = (hash ^ (hash >> 16)) % TYPE_SLOTS;
    TypeEntry entry = type_last->slots[type_work.slot];
    const uint32_t *key = type_last->data + entry.start;
    if (entry.length != type_work.length || memcmp(key, type_work.key, entry.length * sizeof *key)) return 0;
    const uint32_t *patch = key + entry.length;
    for (size_t i = 0; i < type_work.nodes; ++i) {
        TypeNode n = type_work.tree[i];
        const uint32_t *p = patch + 1 + i * 3;
        uint64_t *e = r + n.at;
        e[6] = p[0];
        e[7] = n.callee ? n.callee : p[1] ? type_work.d + p[1] : 0;
        if (n.op == 7) e[8] = 0;
        e[9] = 0;
        e[11] = n.op == 7 && p[2] ? type_work.d + p[2] : p[2];
    }
    // stUn creates two temporary triples per if. Their scope ends before
    // tE returns. Reserve the same arena space, including its exhaustion check.
    r[1] += type_work.marks;
    r[333] = 0;
    r[353] = type_work.begin + patch[0];
    type_publish(patch);
    ++front->typed;
    return r[type_work.d+3];
}

uint64_t fire_type_save(const uint64_t *r, uint64_t result) {
    if (!type_work.length || r[1] != type_work.cursor + type_work.marks ||
        r[332] || r[333] || r[339] || result != r[type_work.d+3] ||
        r[353] < type_work.begin || r[353] >= type_work.end) return result;
    static uint32_t patch[1 + 3 * TYPE_NODES];
    patch[0] = r[353] - type_work.begin;
    for (size_t i = 0; i < type_work.nodes; ++i) {
        TypeNode n = type_work.tree[i];
        const uint64_t *e = r + n.at;
        if (e[0] != n.op || !e[6] || e[6] > 3 || e[8] || e[9] ||
            (n.op == 5 ? e[7] <= type_work.d || e[7] >= type_work.cursor : e[7] != n.callee) ||
            (n.op == 7 && e[11] && (e[11] <= type_work.d || e[11] >= type_work.cursor))) return result;
        uint32_t *p = patch + 1 + i * 3;
        p[0] = e[6];
        p[1] = n.op == 5 ? e[7] - type_work.d : 0;
        p[2] = n.op == 7 && e[11] ? e[11] - type_work.d : e[11];
    }
    type_publish(patch);
    return result;
}

// Scan the current compiler arena directly for the same primitive spelling
// operations as the Fire checker. This is request-local, including in workers.
// Do not retain a binding or a spelling across a scope or source change.
enum { LIVE_ARENA_END = 8388608 };

static int type_same(const uint64_t *r, uint64_t t, const char *s) {
    const unsigned char *base = (const unsigned char *)(uintptr_t)r[2];
    uint64_t off = r[t], n = r[t+1];
    // For names stored in the source, a first-byte mismatch can reject
    // before strlen. Synthetic names can live outside the original input.
    if (n && off < r[3] && base[off] != (unsigned char)*s) return 0;
    return n == strlen(s) && (!n || !memcmp(base + off, s, n));
}

uint64_t fire_type_literal(const uint64_t *r, uint64_t t, const char *s) {
    if (t >= LIVE_ARENA_END - 1) return 2;
    return type_same(r, t, s);
}

// sK and svP may have holes, even before a populated slot.
uint64_t fire_type_literals(const uint64_t *r, uint64_t t, const char *a,
                            const char *b, const char *c, const char *d,
                            const char *e, const char *f) {
    if (t >= LIVE_ARENA_END - 1) return a || b || c || d || e || f ? 7 : 0;
    if (a && type_same(r, t, a)) return 1;
    if (b && type_same(r, t, b)) return 2;
    if (c && type_same(r, t, c)) return 3;
    if (d && type_same(r, t, d)) return 4;
    if (e && type_same(r, t, e)) return 5;
    if (f && type_same(r, t, f)) return 6;
    return 0;
}

// Exact tG recurrence. The caller adds the active declaration table base.
uint64_t fire_type_hash(const unsigned char *p, size_t i, size_t end, uint64_t h) {
    for (; i < end; ++i) h = (h * 31 + p[i]) % 509;
    return h;
}

// tyL walks lets and parameters. stK walks (token,next) pairs up to an
// exclusive sentinel. Both compare by sN: synthetic zero-length tokens
// match only themselves. Fall back to Fire on malformed arena references.
uint64_t fire_type_scope(const uint64_t *r, uint64_t token, uint64_t at,
                         uint64_t stop, uint64_t pairs) {
    if (token >= LIVE_ARENA_END - 1) return LIVE_ARENA_END;
    const unsigned char *src = (const unsigned char *)(uintptr_t)r[2];
    while (at && at != stop) {
        if (at >= LIVE_ARENA_END) return LIVE_ARENA_END;
        int binding = !pairs && r[at] == 7;
        unsigned next = pairs ? 1 : binding ? 11 : 5;
        if (at >= LIVE_ARENA_END - next) return LIVE_ARENA_END;
        uint64_t name = r[at+binding];
        if (token == name) return at;
        if (name >= LIVE_ARENA_END - 1) return LIVE_ARENA_END;
        if (r[token+1] && r[token+1] == r[name+1] &&
            !memcmp(src + r[token], src + r[name], r[token+1])) return at;
        at = r[at+next];
    }
    return 0;
}

// Resolve directly in the current table. Follow the first exact hit in
// the same order as tF and tySt. Recompute on every invocation since
// declaration visibility (including the #std split) can change mid-check.
static uint64_t type_decl_chain(const uint64_t *r, const unsigned char *s,
                                uint64_t off, uint64_t n, unsigned prefix) {
    uint64_t slot = r[100] + fire_type_hash(s, off, off + n, prefix ? 492 : 0);
    if (slot >= LIVE_ARENA_END) return LIVE_ARENA_END;
    for (uint64_t d = r[slot]; d; d = r[d+12]) {
        if (d >= LIVE_ARENA_END - 12 || r[d+1] >= LIVE_ARENA_END - 1)
            return LIVE_ARENA_END;
        uint64_t a = r[d+1], p = r[a];
        if (r[a+1] != n + prefix) continue;
        if (p > PARSE_SLAB || n + prefix > PARSE_SLAB - p) return LIVE_ARENA_END;
        if ((!prefix || !memcmp(s + p, "std.", 4)) && !memcmp(s + p + prefix, s + off, n)) return d;
    }
    return 0;
}

uint64_t fire_type_decl(const uint64_t *r, uint64_t t) {
    if (t >= LIVE_ARENA_END - 1) return LIVE_ARENA_END;
    const unsigned char *src = (const unsigned char *)(uintptr_t)r[2];
    uint64_t off = r[t], n = r[t+1];
    if (off > PARSE_SLAB || n > PARSE_SLAB - off) return LIVE_ARENA_END;
    uint64_t d = type_decl_chain(r, src, off, n, 0);
    if (d == LIVE_ARENA_END || r[4] == 1 || r[4] == 3) return d;
    if (d && (!r[330] || off < r[330] || r[r[d+1]] > r[330])) return d;
    return type_decl_chain(r, src, off, n, 4);
}

// Packed groups of nonempty compiler literal keys. The mask is a
// rejection test only. A hit requires length and exact byte equality.
uint64_t fire_type_set(const uint64_t *r, uint64_t t, uint64_t mask,
                       const unsigned char *table) {
    if (t >= LIVE_ARENA_END - 1) return LIVE_ARENA_END;
    uint64_t n = r[t+1];
    if (!n || n > 25) return 0;
    if (r[t] > PARSE_SLAB - n) return LIVE_ARENA_END;
    const unsigned char *s = (const unsigned char *)(uintptr_t)r[2] + r[t];
    if (!(mask & (UINT64_C(1) << ((s[0] + 17 * n) % 64)))) return 0;
    for (const unsigned char *p = table; *p; p += (*p-'A') + 3) {
        if (n == (unsigned)(*p-'A') && s[0] == p[3] && !memcmp(p+3, s, n))
            return (p[1]-'A') * 26 + p[2]-'A';
    }
    return 0;
}
