// Only the cache index is renamed. SMT and ordinary proof receipts retain
// exact addresses. stnew and bbcat are uninterpreted, and their first
// arguments are opaque syntax-node identities. A bijection on the finite
// set of used sites extends to a permutation of the first argument domain.
// Precompose each interpretation with the inverse permutation. All returned
// values (including rv(bbcat_(...)) in the Int image) then stay unchanged.
//
// Each alias points to a full, independently checked exact receipt. Publish
// aliases only after successful requests and consult only conclusive answers.
enum { SITE_SLOTS = 4096, SITE_LIMIT = 128 };
typedef struct { Digest canonical, exact; } SiteAlias;
static struct {
    size_t count;
    SiteAlias entries[SITE_SLOTS];
} *site_pending;
static SiteAlias *site_index;
static unsigned site_declarations, site_blocked, site_hits;

static void sites_init(void) {
    const char *policy = getenv("FIRE_LIVE_SITES");
    if (!policy || strcmp(policy, "1")) return;
    site_index = calloc(SITE_SLOTS, sizeof *site_index);
    if (site_index) site_pending = live_shared(sizeof *site_pending);
}

// Every unconditional command and its transitive dependencies pass through
// pin(). Reject any occurrence there except the two exact declarations.
// The pinned digest still covers both declarations without normalization.
static void live_sites_pin(const unsigned char *p, size_t n) {
    if (!site_pending || site_blocked) return;
    static const char stat[] = "(declare-fun stnew ((_ BitVec 64)) Stat)";
    static const char cat[] = "(declare-fun bbcat ((_ BitVec 64) ByteBuf Words (_ BitVec 64) (_ BitVec 64) (_ BitVec 64)) (_ BitVec 64))";
    if (n == sizeof stat - 1 && !memcmp(p, stat, n)) site_declarations |= 1;
    else if (n == sizeof cat - 1 && !memcmp(p, cat, n)) site_declarations |= 2;
    else for (size_t i = 0; i + 5 <= n; ++i)
        if (!memcmp(p+i, "stnew", 5) || !memcmp(p+i, "bbcat", 5)) { site_blocked = 1; break; }
}

// Walk the full numbered stream, including reachable definitions and facts.
// Tags 1 and 2 have binary payloads. Never scan their bytes as SMT text.
// Use a fresh tag for the ordered equivalence classes of site literals.
// A byte changed anywhere else, including an ordinary numeral, mode, budget
// or the solver and unconditional context digests, stays part of the key.
static int site_key(Digest digest) {
    static Bytes buf;
    const unsigned char *p = stream.at;
    size_t n = stream.n, start = 0;
    uint32_t seen[SITE_LIMIT], count = 0;
    if (!site_declarations || site_blocked || n > TEXT_LIMIT) return 0;
    buf.n = 0;
    for (size_t i = 2 * sizeof(Digest) + sizeof(uint64_t); i < n;) {
        if (p[i] == 1) { i += 5; continue; }
        if (p[i] == 2) { i += 9; continue; }
        if ((p[i] != 's' && p[i] != 'b') || i+5 > n) { ++i; continue; }
        unsigned family = !memcmp(p+i, "stnew", 5) ? 1 : !memcmp(p+i, "bbcat", 5) ? 2 : 0;
        if (!family) { ++i; continue; }
        if (!(site_declarations & family) || p[i-1] != '(' || i+15 > n ||
            memcmp(p+i+5, " (_ bv", 6)) return 0;
        size_t at = i+11, end = at;
        uint32_t id = 0;
        while (end < n && p[end] >= '0' && p[end] <= '9') {
            id = id * 10 + p[end++] - '0';
            if (id >= 8388608) return 0;
        }
        if (id < 1024 || p[at] == '0' || end+5 > n || memcmp(p+end, " 64)", 4) ||
            p[end+4] != (family == 1 ? ')' : ' ')) return 0;
        id = 2 * id + (family - 1);
        uint32_t j = 0;
        while (j < count && seen[j] != id) ++j;
        if (j == count) {
            if (count == SITE_LIMIT) return 0;
            seen[count++] = id;
        }
        put(&buf, p+start, at-start);
        put(&buf, "\5", 1);
        put(&buf, &j, sizeof j);
        i = start = end;
    }
    if (!count) return 0;
    put(&buf, p+start, n-start);
    return SHA256(buf.at, buf.n, digest) != NULL;
}

static SiteAlias *site_bucket(const Digest key) {
    uint32_t i;
    memcpy(&i, key, sizeof i);
    return site_index + i % SITE_SLOTS;
}

static unsigned char site_lookup(const Digest key, int worker) {
    Digest candidate;
    if (!site_pending || !site_key(candidate)) return 0;
    if (!worker && site_pending->count < SITE_SLOTS) {
        SiteAlias *record = site_pending->entries + site_pending->count++;
        memcpy(record->canonical, candidate, sizeof candidate);
        memcpy(record->exact, key, sizeof record->exact);
    }
    const SiteAlias *record = site_bucket(candidate);
    if (memcmp(record->canonical, candidate, sizeof candidate)) return 0;
    const Answer *item = slot(record->exact);
    return item && (item->answer == PROVED || item->answer == REFUTED) ? item->answer : 0;
}

static void sites_accept(void) {
    if (!site_pending) return;
    for (size_t i = 0; i < site_pending->count; ++i) {
        const SiteAlias *entry = site_pending->entries + i;
        const Answer *a = slot(entry->exact);
        if (a && (a->answer == PROVED || a->answer == REFUTED))
            *site_bucket(entry->canonical) = *entry;
    }
}
