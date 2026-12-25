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
// GAVE_UP on the integer image is never permission: fall back to bit-vectors
// for an obligation and skip an optional rewrite. Do not cache unknown on BV.
enum { GAVE_UP = 1, PROVED = 2, REFUTED = 3 };
typedef struct { Digest key; unsigned char answer; } Answer;
static Answer *fresh; // solved in this run
static size_t fresh_count, fresh_room, hits, misses;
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
    fprintf(stderr, "fire: proof cache disabled: unsafe store or SQLite unavailable\n");
    sqlite3_finalize(lookup);
    lookup = NULL;
    sqlite3_close(db);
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
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || (c && strchr("~!@$%^&*_-+=<>.?/", c));
}

// The length of a generated name at p, or 0. Any other word stays as it is.
static size_t generated(const unsigned char *p, const unsigned char *end, uint64_t *id) {
    static const char *const family[] = { "v", "f", "io", "lit" };
    const unsigned char *q = p;
    while (q < end && symbol(*q)) ++q;
    size_t n = (size_t)(q - p);
    for (uint64_t k = 0; k < 4; ++k) {
        size_t m = strlen(family[k]);
        if (n <= m || n > m + 9 || memcmp(p, family[k], m) || (p[m] == '0' && n > m + 1)) continue;
        uint64_t at = 0;
        size_t i = m;
        while (i < n && p[i] >= '0' && p[i] <= '9') at = at * 10 + (p[i++] - '0');
        if (i == n) { *id = at * 4 + k; return n; }
    }
    return 0;
}

// Compiled text: 1 and a name index for a generated name, else the byte.
// SMT strings, quoted symbols, comments and control bytes never occur.
static int compile(Bytes *out, const unsigned char *p, size_t n) {
    const unsigned char *end = p + n;
    while (p < end) {
        uint64_t id;
        if (*p < 32 || *p > 126 || *p == '"' || *p == '|' || *p == ';') return 0;
        if (!symbol(*p)) { put(out, p++, 1); continue; }
        size_t m = generated(p, end, &id);
        if (m) {
            uint32_t i = name_index(id);
            put(out, "\1", 1);
            put(out, &i, sizeof i);
            p += m;
        } else do put(out, p++, 1); while (p < end && symbol(*p));
    }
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
        if (*p != 1) { put(&stream, p, 1); continue; }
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

static int make_key(const Digest prefix, uint64_t mode, const unsigned char *p, size_t n, Digest key) {
    static Bytes text;
    text.n = 0;
    if (!usable || !compile(&text, p, n)) return 0;
    ++question;
    queue_count = stream.n = 0;
    put(&stream, prefix, sizeof(Digest));
    put(&stream, always, sizeof always);
    put(&stream, &mode, sizeof mode);
    number(text.at, text.n);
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

static void open_store(int trusted) {
    struct stat st;
    umask(077);
    if (!trusted || (mkdir(STORE, 0700) && errno != EEXIST) || !safe(STORE, 1, 077) || !safe(DB, 0, 077) ||
        sqlite3_open(DB, &db) != SQLITE_OK || sqlite3_busy_timeout(db, 100) != SQLITE_OK ||
        // Nothing marks an answer as out of date. Start over when there are too many.
        (!stat(DB, &st) && st.st_size > STORE_LIMIT && !sql("DROP TABLE IF EXISTS answers; VACUUM")) ||
        !sql("PRAGMA trusted_schema=OFF; DROP TABLE IF EXISTS proofs; CREATE TABLE IF NOT EXISTS answers "
             "(digest BLOB PRIMARY KEY, receipt BLOB NOT NULL) WITHOUT ROWID") ||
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

static int known(const Digest key) {
    for (size_t i = 0; i < fresh_count; ++i)
        if (!memcmp(fresh[i].key, key, sizeof(Digest))) return fresh[i].answer;
    if (!db) return 0;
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
    for (;;) {
        uint64_t header[3];
        if (!exact(fd, header, sizeof header)) return 0;
        uint64_t added = header[0], length = header[1];
        if (!added && !length && !header[2]) return 1;
        if (added > TEXT_LIMIT || !length || length > TEXT_LIMIT) return 0;
        text = more(text, added + length, &room, 1);
        if (!exact(fd, text, added + length)) return 0;
        usable = usable && commands(text, added);
        unsigned char answer = 0;
        int keyed = make_key(prefix, header[2], text + added, length, key);
        if (keyed) answer = (unsigned char)known(key);
        if (write(fd, &answer, 1) != 1) return 0;
        if (answer) { ++hits; continue; }
        ++misses;
        if (!exact(fd, &answer, 1) || answer > REFUTED) return 0;
        if (!keyed || !answer) continue;
        fresh = more(fresh, fresh_count + 1, &fresh_room, sizeof *fresh);
        memcpy(fresh[fresh_count].key, key, sizeof key);
        fresh[fresh_count++].answer = answer;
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
        for (ssize_t at = 0; at < n;) {
            ssize_t sent = write(STDOUT_FILENO, buf + at, (size_t)(n - at));
            if (sent < 0 && errno == EINTR) continue;
            if (sent <= 0) return 0;
            at += sent;
        }
    }
}

int main(int argc, char **argv) {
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
    if (chdir(argv[1]) || !fingerprint("firec", compiler) || !fingerprint("fireproof", helper) ||
        socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) {
        fputs("fire: cannot initialize incremental checker\n", stderr);
        return 1;
    }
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
        execv("./firec", args);
        perror("fire: launch compiler");
        _exit(1);
    }
    close(pair[1]);
    signal(SIGPIPE, SIG_IGN);
    open_store(trusted);
    int complete = exchange(pair[0], compiler, helper) && finish(pair[0], emit);
    close(pair[0]);
    int status;
    while (waitpid(child, &status, 0) < 0) if (errno != EINTR) return 1;
    int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
    publish();
    if (!WIFEXITED(status) || (ok && !complete)) fputs("fire: incomplete proof cache protocol\n", stderr);
    sqlite3_finalize(lookup);
    sqlite3_close(db);
    if (stats && !strcmp(stats, "3")) dprintf(3, "{\"hits\":%zu,\"misses\":%zu}\n", hits, misses);
    else fprintf(stderr, "proof cache: hits=%zu misses=%zu\n", hits, misses);
    return complete && ok ? 0 : 1;
}
