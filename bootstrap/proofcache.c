// POSIX side of the compiler's incremental protocol (proofcache.fire). No
// solver or SQLite dependency is added to executables built by Fire.
//
// The compiler asks here before it asks Z3. The key of a question is a digest
// of its text and of every definition it uses, directly or not. Names that the
// compiler generates end in a source position, so they are numbered in order of
// first use instead: an edit elsewhere in the file does not change the key.
//
// The solver sees more than the key covers: definitions of other names, and
// bounds on the lengths of other constants. Those cannot change an answer.
// A definition never does, and each of these facts holds for some value of a
// constant that nothing else mentions. Every other command is part of all keys
// that follow it, and the names in it are never numbered.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sqlite3.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
#define SHA256 CC_SHA256
#else
#include <openssl/sha.h>
#endif

#define STORE "proof-cache"
#define DB STORE "/checks.sqlite3"
#define TEXT_LIMIT 8388608
#define STORE_LIMIT (128 * 1024 * 1024)

typedef unsigned char Digest[32];
#ifdef FIRE_LIVE
// Only the resident host embeds a compiler and accepts precomputed keys.
extern uint64_t fire_compile(uint64_t, char **);
static void live_record(const Digest key, unsigned char answer);
static size_t live_hits(void);
static Digest live_binary;
// Private readiness signal from the helper to the resident controller.
// The compiler itself and all proof workers must drop the write end.
static int live_notify = -1;
#endif
#ifdef FIRE_LIVE_SITE_KEYS
static void live_sites_pin(const unsigned char *p, size_t n);
#endif
// GAVE_UP on the integer image is never permission: fall back to bit-vectors
// for an obligation and skip an optional rewrite. Do not cache unknown on BV.
enum { GAVE_UP = 1, PROVED = 2, REFUTED = 3 };
typedef struct { Digest key; unsigned char answer; } Answer;
static Answer *fresh; // solved in this run
static size_t fresh_count, fresh_room, hits, misses;
static size_t *fresh_index, fresh_slots;
static sqlite3 *db;
static sqlite3_stmt *lookup;

typedef struct { unsigned char *at; size_t n, room; } Bytes;
// A name is a family (v, f, io, lit) and a source position.
typedef struct {
    uint64_t id;
    size_t def, facts;         // 1 + index in texts; a list of facts
    uint64_t seen;             // the last question that used it, and
    uint32_t number;           // its number there
    unsigned char constant, sized, pinned;
} Name;
// Text of the solver context: literal bytes with a name index between them.
typedef struct { size_t from, to, next; } Text;

static Name *names;
static size_t name_count, name_room;
static uint32_t *table;        // open addressing: 1 + index in names
static size_t table_room;
static Text *texts;
static size_t text_count, text_room;
static Bytes context, stream;
static Digest always;          // commands that belong to every later key
static int usable = 1;         // cleared on text that this file does not understand
static uint64_t question;
static uint32_t *queue;
static size_t queue_count, queue_room;

static void *more(void *p, size_t need, size_t *room, size_t size) {
    if (need <= *room) return p;
    size_t n = *room ? *room : 1024;
    while (n < need) n *= 2;
    p = realloc(p, n * size);
    if (!p) { fputs("fire: out of memory\n", stderr); exit(1); }
    *room = n;
    return p;
}

static void put(Bytes *b, const void *p, size_t n) {
    b->at = more(b->at, b->n + n, &b->room, 1);
    memcpy(b->at + b->n, p, n);
    b->n += n;
}

static int exact(int fd, void *buffer, size_t n) {
    unsigned char *p = buffer;
    while (n) {
        ssize_t got = read(fd, p, n);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) return 0;
        p += got;
        n -= got;
    }
    return 1;
}

static int fingerprint(const char *path, Digest digest) {
    int fd = open(path, O_RDONLY);
    struct stat st;
    if (fd < 0) return 0;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size > 0 && st.st_size <= 128 * 1024 * 1024;
    void *data = ok ? malloc((size_t)st.st_size) : NULL;
    ok = data && exact(fd, data, (size_t)st.st_size) && SHA256(data, (size_t)st.st_size, digest);
    free(data);
    close(fd);
    return ok;
}

static int safe(const char *name, int directory, mode_t forbidden) {
    struct stat st;
    if (lstat(name, &st)) return !directory && errno == ENOENT;
    return st.st_uid == geteuid() && !(st.st_mode & forbidden) &&
           (directory ? S_ISDIR(st.st_mode) : S_ISREG(st.st_mode) && st.st_nlink == 1);
}

static void disable(void) {
    int code = db ? sqlite3_errcode(db) & 255 : SQLITE_OK;
    if (code == SQLITE_BUSY || code == SQLITE_LOCKED)
        fputs("fire: proof cache disabled for this run: SQLite store is busy or locked\n", stderr);
    else
        fputs("fire: proof cache disabled: unsafe store or SQLite unavailable\n", stderr);
    sqlite3_finalize(lookup);
    lookup = NULL;
    sqlite3_close_v2(db);
    db = NULL;
}

static int sql(const char *text) {
    return sqlite3_exec(db, text, NULL, NULL, NULL) == SQLITE_OK;
}

static uint32_t name_index(uint64_t id) {
    if (2 * (name_count + 1) > table_room) {
        size_t room = table_room ? table_room * 2 : 4096;
        uint32_t *t = calloc(room, sizeof *t);
        if (!t) { fputs("fire: out of memory\n", stderr); exit(1); }
        for (size_t i = 0; i < name_count; ++i) {
            size_t h = names[i].id * 0x9e3779b97f4a7c15u >> 20 & (room - 1);
            while (t[h]) h = (h + 1) & (room - 1);
            t[h] = (uint32_t)i + 1;
        }
        free(table);
        table = t;
        table_room = room;
    }
    size_t h = id * 0x9e3779b97f4a7c15u >> 20 & (table_room - 1);
    for (; table[h]; h = (h + 1) & (table_room - 1))
        if (names[table[h] - 1].id == id) return table[h] - 1;
    names = more(names, name_count + 1, &name_room, sizeof *names);
    names[name_count] = (Name){ .id = id };
    table[h] = (uint32_t)name_count + 1;
    return (uint32_t)name_count++;
}

static int symbol(unsigned char c) {
    if (c == ' ' || c == '(' || c == ')') return 0;
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || (c && strchr("~!@$%^&*_-+=<>.?/", c));
}

// The caller has already found a whole symbol. Only v, f, io and lit
// followed by a canonical source position are compiler-generated names.
static int generated(const unsigned char *p, size_t n, uint64_t *id) {
    size_t i;
    unsigned family;
    if (n < 2 || n > 12) return 0;
    if (*p == 'v' || *p == 'f') { i = 1; family = *p == 'f'; }
    else if (*p == 'i' && p[1] == 'o') { i = 2; family = 2; }
    else if (n > 3 && !memcmp(p, "lit", 3)) { i = 3; family = 3; }
    else return 0;
    if (i == n || n - i > 9 || (p[i] == '0' && n - i != 1)) return 0;
    uint64_t at = 0;
    for (; i < n; ++i) {
        if (p[i] < '0' || p[i] > '9') return 0;
        at = at * 10 + p[i] - '0';
    }
    *id = at * 4 + family;
    return 1;
}

// Compiled text: 1 and a name index for a generated name, else the byte.
// SMT strings, quoted symbols, comments and control bytes never occur.
static int compile(Bytes *out, const unsigned char *p, size_t n) {
    // Copy runs of unchanged SMT text at once. Only a whole symbol can
    // be a generated name, including when it follows another long token.
    const unsigned char *start = p, *end = p + n;
    while (p < end) {
        if (*p < 32 || *p > 126 || *p == '"' || *p == '|' || *p == ';') return 0;
        if (!symbol(*p)) { ++p; continue; }
        uint64_t id;
        const unsigned char *q = p + 1;
        while (q < end && symbol(*q)) ++q;
        if (generated(p, (size_t)(q - p), &id)) {
            uint32_t i = name_index(id);
            if (start != p) put(out, start, p - start);
            put(out, "\1", 1);
            put(out, &i, sizeof i);
            start = q;
        }
        p = q;
    }
    if (start != p) put(out, start, p - start);
    return 1;
}

static void add_always(const void *p, size_t n) {
    uint64_t length = n;
    stream.n = 0;
    put(&stream, always, sizeof always);
    put(&stream, &length, sizeof length);
    put(&stream, p, n);
    SHA256(stream.at, stream.n, always);
}

// Give names in a command that belongs to every key their own spelling, there
// and in every question. So they cannot be taken for another name.
static void pin(size_t from, size_t to);
static void pin_name(uint32_t i) {
    if (names[i].pinned) return;
    names[i].pinned = 1;
    if (names[i].def) pin(texts[names[i].def - 1].from, texts[names[i].def - 1].to);
    for (size_t f = names[i].facts; f; f = texts[f - 1].next) pin(texts[f - 1].from, texts[f - 1].to);
}

static void pin(size_t from, size_t to) {
#ifdef FIRE_LIVE_SITE_KEYS
    live_sites_pin(context.at + from, to - from);
#endif
    Bytes plain = { 0 };
    for (size_t at = from; at < to; ++at) {
        if (context.at[at] != 1) { put(&plain, context.at + at, 1); continue; }
        uint32_t i;
        memcpy(&i, context.at + at + 1, sizeof i);
        at += sizeof i;
        put(&plain, "\1", 1);
        put(&plain, &names[i].id, sizeof names[i].id);
        pin_name(i);
    }
    add_always(plain.at, plain.n);
    free(plain.at);
}

// Matches compiled text. # is a name, % is a number below 2^32.
static int matches(const unsigned char *p, const unsigned char *end, const char *shape, uint32_t *name) {
    for (; *shape; ++shape) {
        if (p >= end) return 0;
        if (*shape == '#') {
            if (*p != 1) return 0;
            memcpy(name, p + 1, sizeof *name);
            p += 1 + sizeof *name;
        } else if (*shape == '%') {
            uint64_t v = 0;
            const unsigned char *q = p;
            while (p < end && *p >= '0' && *p <= '9' && v < 1ull << 32) v = v * 10 + (*p++ - '0');
            if (p == q || v >= 1ull << 32) return 0;
        } else if (*p++ != (unsigned char)*shape) return 0;
    }
    return p == end;
}

// One command of the solver context, which only grows.
static int command(const unsigned char *p, size_t n) {
    static const char *const facts[] = {
        "(assert (= (wlen #) (_ bv% 64)))",
        "(assert (bvule (wlen #) (_ bv17592186044416 64)))",
        "(assert (bvule (bblen #) (_ bv17592186044416 64)))",
    };
    static const char *const definitions[] = { "(declare-const ", "(declare-fun ", "(define-fun " };
    size_t from = context.n;
    if (!compile(&context, p, n)) return 0;
    const unsigned char *at = context.at + from, *end = context.at + context.n;
    texts = more(texts, text_count + 1, &text_room, sizeof *texts);
    texts[text_count++] = (Text){ from, context.n, 0 };
    uint32_t i = 0;
    for (size_t k = 0; k < 3; ++k) {
        size_t m = strlen(definitions[k]);
        if ((size_t)(end - at) < m + 5 || memcmp(at, definitions[k], m) || at[m] != 1) continue;
        memcpy(&i, at + m + 1, sizeof i);
        // A name used before its definition, or defined twice, is not ours.
        if (names[i].def || names[i].pinned || names[i].seen) return 0;
        names[i].def = text_count;
        names[i].constant = k == 0;
        return 1;
    }
    for (size_t k = 0; k < sizeof facts / sizeof *facts; ++k) {
        if (!matches(at, end, facts[k], &i) || !names[i].constant || names[i].pinned) continue;
        // Two lengths could contradict each other.
        if (k == 0 && names[i].sized++) break;
        // Keep them in order.
        size_t *link = &names[i].facts;
        while (*link) link = &texts[*link - 1].next;
        *link = text_count;
        return 1;
    }
    pin(from, context.n);
    return 1;
}

static int commands(const unsigned char *p, size_t n) {
    size_t depth = 0, start = 0;
    for (size_t i = 0; i < n; ++i) {
        if (p[i] == '(') { if (!depth++) start = i; }
        else if (p[i] == ')') {
            if (!depth || (!--depth && !command(p + start, i + 1 - start))) return 0;
        } else if (!depth && p[i] != ' ' && p[i] != '\n') return 0;
    }
    return !depth;
}

static void number(const unsigned char *p, size_t n) {
    for (const unsigned char *end = p + n; p < end; ++p) {
        if (*p != 1) {
            const unsigned char *next = memchr(p, 1, (size_t)(end - p));
            if (!next) { put(&stream, p, (size_t)(end - p)); return; }
            put(&stream, p, (size_t)(next - p));
            p = next;
        }
        uint32_t i;
        memcpy(&i, p + 1, sizeof i);
        p += sizeof i;
        if (names[i].pinned) {
            put(&stream, "\2", 1);
            put(&stream, &names[i].id, sizeof names[i].id);
            continue;
        }
        if (names[i].seen != question) {
            names[i].seen = question;
            names[i].number = (uint32_t)queue_count;
            queue = more(queue, queue_count + 1, &queue_room, sizeof *queue);
            queue[queue_count++] = i;
        }
        put(&stream, "\1", 1);
        put(&stream, &names[i].number, sizeof names[i].number);
    }
}

static void start_question(const Digest prefix, uint64_t mode) {
    ++question;
    queue_count = stream.n = 0;
    put(&stream, prefix, sizeof(Digest));
    put(&stream, always, sizeof always);
    put(&stream, &mode, sizeof mode);
}

#ifdef FIRE_LIVE
#include "live/proof_prefix.h"
#endif

static int make_key(const Digest prefix, uint64_t mode, const unsigned char *p, size_t n, Digest key) {
    static Bytes text;
    text.n = 0;
    if (!usable) return 0;
#ifdef FIRE_LIVE
    if (use_prefix(n)) {
        if (!prefix_query(&text, prefix, mode, p, n)) return 0;
    } else
#endif
    {
        if (!compile(&text, p, n)) return 0;
        start_question(prefix, mode);
        number(text.at, text.n);
    }
    for (size_t q = 0; q < queue_count; ++q) {
        const Name *name = &names[queue[q]];
        put(&stream, "\3", 1);
        if (name->def) number(context.at + texts[name->def - 1].from, texts[name->def - 1].to - texts[name->def - 1].from);
        for (size_t f = name->facts; f; f = texts[f - 1].next) {
            put(&stream, "\4", 1);
            number(context.at + texts[f - 1].from, texts[f - 1].to - texts[f - 1].from);
        }
    }
    return SHA256(stream.at, stream.n, key) != NULL;
}

// 1 if both tables are there and the old one is not, -1 if nobody can tell. Takes no write lock.
static int has_tables(void) {
    sqlite3_stmt *tables = NULL;
    int found = -1;
    if (sqlite3_prepare_v2(db, "SELECT sum(name IN ('answers','functions'))=2 AND sum(name='proofs')=0 FROM sqlite_master",
                           -1, &tables, NULL) == SQLITE_OK && sqlite3_step(tables) == SQLITE_ROW)
        found = sqlite3_column_int(tables, 0);
    // The reason of a failure has to stay in the connection for disable().
    if (sqlite3_finalize(tables) != SQLITE_OK) found = -1;
    return found;
}

static int too_large(void) {
    struct stat st;
    return !stat(DB, &st) && st.st_size > STORE_LIMIT;
}

// Checks can start together. One makes or resets the tables, the others wait for it.
static int make_tables(void) {
    if (!sql("BEGIN IMMEDIATE")) return 0;
    // Nothing marks an answer as out of date. Start over when there are too many.
    int reset = too_large();
    return (!reset || sql("DROP TABLE IF EXISTS answers; DROP TABLE IF EXISTS functions")) &&
        sql("DROP TABLE IF EXISTS proofs; CREATE TABLE IF NOT EXISTS answers "
            "(digest BLOB PRIMARY KEY, receipt BLOB NOT NULL) WITHOUT ROWID;"
            "CREATE TABLE IF NOT EXISTS functions (digest BLOB PRIMARY KEY, receipt BLOB NOT NULL) WITHOUT ROWID;"
            "COMMIT") && (!reset || sql("VACUUM"));
}

static void open_store(int trusted) {
    umask(077);
    if (!trusted || (mkdir(STORE, 0700) && errno != EEXIST) || !safe(STORE, 1, 077) || !safe(DB, 0, 077) ||
        sqlite3_open(DB, &db) != SQLITE_OK || sqlite3_busy_timeout(db, 3000) != SQLITE_OK ||
        !sql("PRAGMA trusted_schema=OFF")) {
        disable();
        return;
    }
    int ready = has_tables();
    if (ready < 0 || ((!ready || too_large()) && !make_tables()) ||
        sqlite3_prepare_v2(db, "SELECT receipt FROM answers WHERE digest=?", -1, &lookup, NULL) != SQLITE_OK)
        disable();
}

// A receipt is the answer and a checksum of both.
static int seal(const Digest key, unsigned char answer, unsigned char receipt[33]) {
    unsigned char both[33];
    memcpy(both, key, sizeof(Digest));
    receipt[0] = both[32] = answer;
    return SHA256(both, sizeof both, receipt + 1) != NULL;
}

// Keep fresh in publication order. A digest prefix selects a starting slot,
// but only the full digest can identify an answer. Slots hold 1 + the index.
static size_t fresh_slot(const Digest key) {
    size_t h;
    memcpy(&h, key, sizeof h);
    h &= fresh_slots - 1;
    while (fresh_index[h] && memcmp(fresh[fresh_index[h] - 1].key, key, sizeof(Digest)))
        h = (h + 1) & (fresh_slots - 1);
    return h;
}

static void remember(const Digest key, unsigned char answer) {
    if (2 * (fresh_count + 1) > fresh_slots) {
        fresh_index = more(fresh_index, 2 * (fresh_count + 1), &fresh_slots, sizeof *fresh_index);
        memset(fresh_index, 0, fresh_slots * sizeof *fresh_index);
        for (size_t i = 0; i < fresh_count; ++i) fresh_index[fresh_slot(fresh[i].key)] = i + 1;
    }
    fresh = more(fresh, fresh_count + 1, &fresh_room, sizeof *fresh);
    fresh_index[fresh_slot(key)] = fresh_count + 1;
    memcpy(fresh[fresh_count].key, key, sizeof(Digest));
    fresh[fresh_count++].answer = answer;
}

static void end_reads(void) {
    if (db && !sqlite3_get_autocommit(db) && !sql("COMMIT")) disable();
}

static int known(const Digest key) {
    size_t index = fresh_count ? fresh_index[fresh_slot(key)] : 0;
    if (index) return fresh[index - 1].answer;
    if (!db) return 0;
    if (sqlite3_get_autocommit(db) && !sql("BEGIN DEFERRED")) { disable(); return 0; }
    unsigned char expected[33];
    int rc = sqlite3_bind_blob(lookup, 1, key, sizeof(Digest), SQLITE_STATIC), answer = 0;
    if (rc == SQLITE_OK) rc = sqlite3_step(lookup);
    if (rc == SQLITE_ROW && sqlite3_column_type(lookup, 0) == SQLITE_BLOB && sqlite3_column_bytes(lookup, 0) == sizeof expected) {
        const unsigned char *found = sqlite3_column_blob(lookup, 0);
        if (found && *found >= GAVE_UP && *found <= REFUTED && seal(key, *found, expected) && !memcmp(expected, found, sizeof expected))
            answer = *found;
    }
    sqlite3_reset(lookup);
    if (rc != SQLITE_ROW && rc != SQLITE_DONE) disable();
    return answer;
}

// No write lock while Z3 runs. Every answer stands on its own, so those of a
// check that fails later are kept as well.
static void publish(void) {
    if (!db || !fresh_count) return;
    sqlite3_stmt *insert = NULL;
    int ok = sql("BEGIN IMMEDIATE") && sqlite3_prepare_v2(db,
        "INSERT OR REPLACE INTO answers VALUES (?,?)", -1, &insert, NULL) == SQLITE_OK;
    for (size_t i = 0; ok && i < fresh_count; ++i) {
        unsigned char receipt[33];
        ok = seal(fresh[i].key, fresh[i].answer, receipt) &&
             sqlite3_bind_blob(insert, 1, fresh[i].key, sizeof(Digest), SQLITE_STATIC) == SQLITE_OK &&
             sqlite3_bind_blob(insert, 2, receipt, sizeof receipt, SQLITE_TRANSIENT) == SQLITE_OK &&
             sqlite3_step(insert) == SQLITE_DONE && sqlite3_reset(insert) == SQLITE_OK;
    }
    sqlite3_finalize(insert);
    if (!ok || !sql("COMMIT")) disable();
}

// After proving and before folding, the compiler describes each eligible
// declaration in callee-first order. No source positions, arena IDs or
// absolute call addresses go into the persistent cache. A self edge gets
// a separate tag. A missing callee key disqualifies the entire caller.
enum { DESCRIBE = 10000000, SAVE = 20000000, FETCH = 30000000, BUCKETS = 8192 };
typedef struct Function {
    uint64_t id;
    Digest key, layout;
    struct Function *next_id, *next_key, *next;
    int requested;
    unsigned unit;  // pc counts x86 bytes or ARM instruction words
    Bytes receipt;
} Function;
static Function *by_id[BUCKETS], *by_key[BUCKETS], *first, **last = &first;
static size_t function_hits, function_misses, function_skips;
static Bytes frame;

static size_t bucket(const Digest key) {
    return (key[0] + 256u * key[1]) % BUCKETS;
}

static Function *function_id(uint64_t id) {
    for (Function *f = by_id[id % BUCKETS]; f; f = f->next_id)
        if (f->id == id) return f;
    return NULL;
}

static Function *function_key(const Digest key) {
    for (Function *f = by_key[bucket(key)]; f; f = f->next_key)
        if (!memcmp(f->key, key, sizeof(Digest))) return f;
    return NULL;
}

static void describe(const Digest prefix, uint64_t id, uint64_t n, size_t size) {
    if (!db || !id || function_id(id) || size % 8 || size < 24) return;
    // Target flags, signature, parameter types terminated by zero. Each
    // body node carries five scalar fields followed by a resolved callee.
    const unsigned char *fields = frame.at + n;
    size_t start = 16;
    uint64_t param;
    do {
        if (start == size) return;
        memcpy(&param, fields + start, 8);
        start += 8;
    } while (param);
    stream.n = 0;
    put(&stream, prefix, sizeof(Digest));
    put(&stream, &n, 8);
    put(&stream, frame.at, n + start);
    for (size_t at = start; at < size;) {
        uint64_t node, ref;
        memcpy(&node, fields + at, 8);
        if (!node) { put(&stream, fields + at, 8); at += 8; continue; }
        if (size - at < 48) return;
        memcpy(&ref, fields + at + 40, 8);
        put(&stream, fields + at, 40);
        at += 48;
        if (!ref || ref == id) put(&stream, ref ? "\1" : "\0", 1);
        else {
            Function *callee = function_id(ref);
            if (!callee) return;
            put(&stream, "\2", 1);
            put(&stream, callee->key, sizeof(Digest));
        }
    }
    Function *f = calloc(1, sizeof *f);
    if (!f || !SHA256(stream.at, stream.n, f->key)) { free(f); return; }
    *last = f;
    last = &f->next;
    f->id = id;
    unsigned target = *fields & 7;
    f->unit = target >= 1 && target <= 3 ? 1 : 4;
    f->next_id = by_id[id % BUCKETS];
    by_id[id % BUCKETS] = f;
    size_t h = bucket(f->key);
    f->next_key = by_key[h];
    by_key[h] = f;
}

// The receipt holds a checksum of (layout key, payload), then the text
// length, unpatched bytes, and (relative site, opcode, callee key) records.
static void save_function(uint64_t id, uint64_t n, size_t sites) {
    Function *f = function_id(id);
    if (!f || !f->requested || !n || sites % 24) return;
    f->requested = 0;
    Bytes b = {0};
    put(&b, f->layout, sizeof(Digest));
    put(&b, &n, 8);
    put(&b, frame.at, n);
    for (size_t at = n; at < n + sites; at += 24) {
        uint64_t ref;
        memcpy(&ref, frame.at + at + 8, 8);
        Function *callee = function_id(ref);
        if (!callee) { free(b.at); return; }
        put(&b, frame.at + at, 8);
        put(&b, frame.at + at + 16, 8);
        put(&b, callee->key, sizeof(Digest));
    }
    Digest sum;
    if (!SHA256(b.at, b.n, sum)) { free(b.at); return; }
    memcpy(b.at, sum, sizeof sum);
    f->receipt = b;
}

static int restore(Function *f, const unsigned char *data, size_t size) {
    if (!data || size < 41 || size > 3 * TEXT_LIMIT + 40) return 0;
    uint64_t n;
    memcpy(&n, data + 32, 8);
    if (!n || n % f->unit || n > TEXT_LIMIT || n > size - 40 || (size - 40 - n) % 48) return 0;
    stream.n = 0;
    put(&stream, f->layout, sizeof(Digest));
    put(&stream, data + 32, size - 32);
    Digest sum;
    if (!SHA256(stream.at, stream.n, sum) || memcmp(data, sum, sizeof sum)) return 0;
    uint64_t header[] = {n, (size - 40 - n) / 2};
    if (header[1] > TEXT_LIMIT) return 0;
    frame.n = 0;
    put(&frame, header, sizeof header);
    put(&frame, data + 40, n);
    for (size_t at = 40 + n; at < size; at += 48) {
        Function *callee = function_key(data + at + 16);
        uint64_t site;
        memcpy(&site, data + at, 8);
        if (!callee || n < 4 || site > (n - 4) / f->unit) return 0;
        put(&frame, data + at, 8);
        put(&frame, &callee->id, 8);
        put(&frame, data + at + 8, 8);
    }
    return 1;
}

static int send_all(int fd, const unsigned char *p, size_t n) {
    while (n) {
        ssize_t sent = write(fd, p, n);
        if (sent < 0 && errno == EINTR) continue;
        if (sent <= 0) return 0;
        n -= sent;
        p += sent;
    }
    return 1;
}

// One read snapshot and one response per module. Never hold a database
// lock while the compiler emits code. Missing or oversized entries use the
// ordinary emitter. The batch stays bounded even when the input will fail
// later on the 8 MiB object limit.
static int fetch_functions(int fd, uint64_t count, uint64_t outgoing) {
    sqlite3_stmt *fetch = NULL;
    Bytes batch = {0};
    function_skips = count;
    if (db && first && (!sql("BEGIN DEFERRED") || sqlite3_prepare_v2(db,
        "SELECT receipt FROM functions WHERE digest=?", -1, &fetch, NULL) != SQLITE_OK)) disable();
    for (Function *f = first; db && f; f = f->next) {
        // The ARM outgoing argument area depends on the whole module.
        struct { Digest key; uint64_t outgoing; } layout = {.outgoing = outgoing};
        memcpy(layout.key, f->key, sizeof(Digest));
        if (!SHA256((const unsigned char *)&layout, sizeof layout, f->layout)) continue;
        int rc = sqlite3_bind_blob(fetch, 1, f->layout, sizeof(Digest), SQLITE_STATIC);
        if (rc == SQLITE_OK) rc = sqlite3_step(fetch);
        int ok = rc == SQLITE_ROW && sqlite3_column_type(fetch, 0) == SQLITE_BLOB &&
                 restore(f, sqlite3_column_blob(fetch, 0), sqlite3_column_bytes(fetch, 0));
        sqlite3_reset(fetch);
        if (rc != SQLITE_ROW && rc != SQLITE_DONE) { disable(); break; }
        if (batch.n + 8 + (ok ? frame.n : 16) > 4 * TEXT_LIMIT) continue;
        --function_skips;
        put(&batch, &f->id, 8);
        if (ok) {
            ++function_hits;
            put(&batch, frame.at, frame.n);
        } else {
            ++function_misses;
            f->requested = 1;
            uint64_t empty[2] = {0, 0};
            put(&batch, empty, sizeof empty);
        }
    }
    sqlite3_finalize(fetch);
    end_reads();
    uint64_t length = batch.n;
    int sent = send_all(fd, (unsigned char *)&length, 8) && send_all(fd, batch.at, batch.n);
    free(batch.at);
    return sent;
}

static void publish_functions(void) {
    if (!db || !function_misses) return;
    sqlite3_stmt *insert = NULL;
    int ok = sql("BEGIN IMMEDIATE") && sqlite3_prepare_v2(db,
        "INSERT OR REPLACE INTO functions VALUES (?,?)", -1, &insert, NULL) == SQLITE_OK;
    for (size_t h = 0; ok && h < BUCKETS; ++h)
        for (Function *f = by_id[h]; ok && f; f = f->next_id) {
            if (!f->receipt.n) continue;
            ok = sqlite3_bind_blob(insert, 1, f->layout, sizeof(Digest), SQLITE_STATIC) == SQLITE_OK &&
                 sqlite3_bind_blob(insert, 2, f->receipt.at, (int)f->receipt.n, SQLITE_STATIC) == SQLITE_OK &&
                 sqlite3_step(insert) == SQLITE_DONE && sqlite3_reset(insert) == SQLITE_OK;
        }
    sqlite3_finalize(insert);
    if (!ok || !sql("COMMIT")) disable();
}

// Each question: the length of the context added since the last one, the length
// of the question, the logic and budget (its preludes are the compiler's); then both texts.
// The reply is an answer, or 0; then the compiler sends one, or 0 for nothing to keep.
static int exchange(int fd, const Digest compiler, const Digest helper) {
    struct { Digest compiler, helper, library; uint64_t solver[2]; } origin = {0};
    const char *library = getenv("FIRE_INTERNAL_SOLVER");
    if (library && !strcmp(library, "unknown")) {
        fputs("fire: cannot identify solver library\n", stderr);
        disable();
    }
    if (library && !SHA256((const unsigned char *)library, strlen(library), origin.library)) return 0;
    Digest active, prefix, key;
    unsigned char *text = NULL;
    size_t room = 0;
    memcpy(origin.compiler, compiler, sizeof(Digest));
    memcpy(origin.helper, helper, sizeof(Digest));
    if (!exact(fd, origin.solver, sizeof origin.solver) || !fingerprint("firec", active) ||
        memcmp(compiler, active, sizeof active) || !SHA256((const unsigned char *)&origin, sizeof origin, prefix)) return 0;
#ifdef FIRE_LIVE
    unsigned char enabled = db != NULL;
    if (!send_all(fd, prefix, sizeof prefix) || !send_all(fd, &enabled, 1)) return 0;
#endif
    unsigned consecutive = 0;
    for (;;) {
        uint64_t header[3];
        if (!exact(fd, header, sizeof header)) return 0;
        uint64_t added = header[0], length = header[1];
        if (!added && !length && !header[2]) return 1;
        if (header[2] >= DESCRIBE) {
            end_reads();
            if (header[2] == FETCH) {
                if (!fetch_functions(fd, added, length)) return 0;
            } else {
                int saving = header[2] >= SAVE;
                uint64_t size = header[2] - (saving ? SAVE : DESCRIBE);
                if (length > TEXT_LIMIT || size > TEXT_LIMIT || !length) return 0;
                frame.at = more(frame.at, length + size, &frame.room, 1);
                if (!exact(fd, frame.at, length + size)) return 0;
                if (saving) save_function(added, length, size);
                else describe(prefix, added, length, size);
            }
            continue;
        }
        if (added > TEXT_LIMIT || !length || length > TEXT_LIMIT) return 0;
        text = more(text, added + length, &room, 1);
        if (!exact(fd, text, added + length)) return 0;
        unsigned char answer = 0;
#ifdef FIRE_LIVE
        // Only the linked Fire compiler can reach this private socket.
        // It normalized the question with this request's prefix in-process.
        if (added || length != sizeof key || header[2] > 1) return 0;
        int keyed = (int)header[2];
        memcpy(key, text, sizeof key);
#else
        usable = usable && commands(text, added);
        int keyed = make_key(prefix, header[2], text + added, length, key);
#endif
        if (keyed) answer = (unsigned char)known(key);
        // Share a read transaction across hits, including any intervening
        // in-memory hits. Release it before a miss lets the compiler call Z3.
        if (!answer || ++consecutive == 128) {
            end_reads();
            consecutive = 0;
        }
        if (write(fd, &answer, 1) != 1) return 0;
        if (answer) ++hits;
        else {
            ++misses;
            if (!exact(fd, &answer, 1) || answer > REFUTED) return 0;
            if (keyed && answer) remember(key, answer);
        }
#ifdef FIRE_LIVE
        if (keyed && answer) live_record(key, answer);
#endif
    }
}

// The same compiler process that discharged the obligations emits the object
// after the end frame. Drain it before waiting for the child, even on objects
// larger than the socket buffer. The driver only publishes on success.
static int finish(int fd, int emit) {
    unsigned char buf[65536];
    int received = 0;
    for (;;) {
        ssize_t n = read(fd, buf, sizeof buf);
        if (n < 0 && errno == EINTR) continue;
        if (!n) return received == emit;
        if (n < 0 || !emit) return 0;
        received = 1;
        if (!send_all(STDOUT_FILENO, buf, (size_t)n)) return 0;
    }
}

#ifdef FIRE_LIVE
static int compile_once(int argc, char **argv) {
    const char *helper_name = "firelive";
#else
int main(int argc, char **argv) {
    const char *helper_name = "fireproof";
#endif
    // fireproof DIR [--emit [--TARGET] [--lib NAME]]
    int emit = argc > 2;
    if (argc < 2 || (emit && strcmp(argv[2], "--emit"))) return 2;
    char *args[6] = {"firec"};
    int n = 1, at = 3;
    if (at < argc && strcmp(argv[at], "--lib")) args[n++] = argv[at++];
    args[n++] = "--incremental";
    if (!emit) args[n++] = "--check";
    else if (at < argc) {
        if (argc - at != 2 || strcmp(argv[at], "--lib")) return 2;
        args[n++] = "--lib";
        args[n++] = argv[at + 1];
    }
    int trusted = safe(argv[1], 1, 022);
    int pair[2];
    Digest compiler, helper;
    if (chdir(argv[1]) || !fingerprint("firec", compiler) || !fingerprint(helper_name, helper) ||
        socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) {
        fputs("fire: cannot initialize incremental checker\n", stderr);
        return 1;
    }
#ifdef FIRE_LIVE
    if (memcmp(helper, live_binary, sizeof helper)) {
        fputs("fire: resident compiler changed, restart the session\n", stderr);
        return 1;
    }
#endif
    const char *stats = getenv("FIRE_INTERNAL_CHECK_STATS");
    pid_t child = fork();
    if (child < 0) { perror("fire: fork"); return 1; }
    if (!child) {
        close(pair[0]);
        if (dup2(pair[1], STDOUT_FILENO) < 0) _exit(1);
        close(pair[1]);
        // firec reserves 3 for stats and 4 for a copy of stdout. A worker that
        // outlives the compiler must not keep either report pipe open.
        if (stats && !strcmp(stats, "3")) close(3);
        close(4);
#ifdef FIRE_LIVE
        if (live_notify >= 0) close(live_notify);
        fire_compile((uint64_t)n, args);
#else
        execv("./firec", args);
        perror("fire: launch compiler");
#endif
        _exit(1);
    }
    close(pair[1]);
    signal(SIGPIPE, SIG_IGN);
    open_store(trusted);
    int complete = exchange(pair[0], compiler, helper);
    end_reads();
    if (complete) complete = finish(pair[0], emit);
    close(pair[0]);
    int status;
    while (waitpid(child, &status, 0) < 0) if (errno != EINTR) return 1;
    int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
#ifdef FIRE_LIVE
    // finish consumed EOF, including all object bytes. No writer remains
    // after the successful compiler exit. Cache writes are independent.
    if (live_notify >= 0) {
        // This is only a readiness hint. EOF without the byte selects
        // the ordinary single-frame response after the helper exits.
        if (complete && ok && emit && !send_all(live_notify, (const unsigned char *)"R", 1)) {
            const char *trace = getenv("FIRE_LIVE_OVERLAP_STATS");
            if (trace && !strcmp(trace, "1"))
                fputs("resident link: readiness notice unavailable\n", stderr);
        }
        close(live_notify);
    }
#endif
    publish();
    if (complete && ok) publish_functions();
    const char *detail = getenv("FIRE_CACHE_STATS");
#ifdef FIRE_LIVE
    hits += live_hits();
    if (detail && !strcmp(detail, "1")) fprintf(stderr, "resident proofs: hits=%zu\n", live_hits());
#endif
    if (emit && detail && !strcmp(detail, "1"))
        fprintf(stderr, "function cache: hits=%zu misses=%zu skipped=%zu\n", function_hits, function_misses, function_skips);
    if (!WIFEXITED(status) || (ok && !complete)) fputs("fire: incomplete proof cache protocol\n", stderr);
    sqlite3_finalize(lookup);
    sqlite3_close(db);
    if (stats && !strcmp(stats, "3")) dprintf(3, "{\"hits\":%zu,\"misses\":%zu}\n", hits, misses);
    else fprintf(stderr, "proof cache: hits=%zu misses=%zu\n", hits, misses);
    return complete && ok ? 0 : 1;
}
