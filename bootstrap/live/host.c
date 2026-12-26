// Keep a pristine copy of the linked Fire compiler in this foreground process.
// Each edit gets copy-on-write compiler and helper state, so a syntax error,
// an early sys_exit or a failed solver cannot leave a half-reset arena. Only
// complete requests publish answers to the next edit's in-memory table.
#define _DEFAULT_SOURCE 1
#define _DARWIN_C_SOURCE 1
#define FIRE_LIVE 1
#include "../proofcache.c"
#include <sys/mman.h>

enum { SLOTS = 65536, PROBES = 8, INPUT_LIMIT = 1114113, OBJECT_LIMIT = 128 * 1024 * 1024 };
// Successful requests exchange immutable front-end snapshots with the next
// compiler child. Server and compiler have the same address space layout,
// but no checkpoint relies on an allocation made in a previous child.
static struct Front { uint64_t parsed, typed, proved; } *front;
static void *live_shared(size_t bytes) {
    void *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANON, -1, 0);
    return p == MAP_FAILED ? NULL : p;
}

#include "parse.h"
#include "type.h"
#include "terms.h"

static Answer cache[SLOTS];
static int populated;
static struct Batch {
    size_t count, hits;
    Answer answers[SLOTS];
} *updates;

// Probe a bounded neighborhood. Always compare the full digest. Eviction
// and collisions can cost a lookup but can never substitute an answer.
static Answer *slot(const Digest key) {
    uint32_t start;
    memcpy(&start, key, sizeof start);
    for (unsigned i = 0; i < PROBES; ++i) {
        Answer *item = cache + (start + i) % SLOTS;
        if (!item->answer || !memcmp(item->key, key, sizeof(Digest))) return item;
    }
    return NULL;
}

static size_t live_hits(void) { return updates->hits; }

// Only the helper writes this log, after a receipt check or proofTell.
// The controller reads it after waitpid. The compiler only writes hits.
static void live_record(const Digest key, unsigned char answer) {
    if (updates->count == SLOTS) return;
    Answer *item = &updates->answers[updates->count++];
    memcpy(item->key, key, sizeof(Digest));
    item->answer = answer;
}

static void accept_batch(void) {
    for (size_t i = 0; i < updates->count; ++i) {
        Answer *item = updates->answers + i, *where = slot(item->key);
        if (!where) {
            uint32_t index;
            memcpy(&index, item->key, sizeof index);
            where = cache + index % SLOTS;
        }
        *where = *item;
        populated = 1;
    }
}

// Called in the compiler child. Neither SQLite nor a live solver context
// is inherited from the controller. The key algorithms are shared with
// ordinary --incremental, including unknown-mode and context fallbacks.
static Digest identity;
static unsigned char enabled;
static size_t context_sent;

static _Noreturn void bad_reply(void) {
    fputs("fire: invalid resident proof protocol\n", stderr);
    _exit(1);
}

uint64_t fire_live_begin(void) {
    if (!exact(1, identity, sizeof identity) || !exact(1, &enabled, 1)) bad_reply();
    return 0;
}

uint64_t fire_live_ask(const unsigned char *base, uint64_t length,
                       const unsigned char *query, uint64_t size, uint64_t mode, uint64_t worker) {
    if (worker && (!enabled || !populated)) return 0;
    if (length < context_sent || length > TEXT_LIMIT || !size || size > TEXT_LIMIT ||
        query != base + length || size > TEXT_LIMIT - length) bad_reply();
    usable = usable && commands(base + context_sent, length - context_sent);
    context_sent = length;
    struct { uint64_t added, size, keyed; Digest key; } request = {0, sizeof(Digest), 0, {0}};
    request.keyed = make_key(identity, mode, query, size, request.key);
    if (enabled && request.keyed) {
        Answer *item = slot(request.key);
        if (item && item->answer) {
            if (!worker) ++updates->hits;
            return item->answer;
        }
    }
    if (worker) return 0;
    unsigned char result;
    if (!send_all(1, (unsigned char *)&request, sizeof request) ||
        !exact(1, &result, 1) || result > REFUTED) bad_reply();
    return result;
}

// Input is a length-delimited snapshot, never a filename or compiler flags.
// The driver receives a completed object only after a successful child exit.
static int request(int argc, char **argv, const unsigned char *source, size_t n) {
    FILE *input = tmpfile(), *output = tmpfile();
    if (!input || !output || fwrite(source, 1, n, input) != n || fseek(input, 0, SEEK_SET)) return 0;
    updates->count = updates->hits = 0;
    memset(front, 0, sizeof *front);
    parse_reset();
    type_reset();
    terms_reset();
    pid_t pid = fork();
    if (pid < 0) return 0;
    if (!pid) {
        if (dup2(fileno(input), 0) < 0 || dup2(fileno(output), 1) < 0) _exit(1);
        fclose(input);
        fclose(output);
        _exit(compile_once(argc, argv));
    }
    fclose(input);
    int status;
    while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) return 0;
    int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
    struct stat st;
    if (fstat(fileno(output), &st) || st.st_size < 0 || st.st_size > OBJECT_LIMIT ||
        lseek(fileno(output), 0, SEEK_SET) != 0) return 0;
    if (ok) {
        accept_batch();
        parse_accept();
        type_accept();
        terms_accept();
    }
    const char *detail = getenv("FIRE_CACHE_STATS");
    if (detail && !strcmp(detail, "1"))
        fprintf(stderr, "front cache: parsed=%llu typed=%llu proved=%llu\n",
                (unsigned long long)front->parsed, (unsigned long long)front->typed,
                (unsigned long long)front->proved);
    uint64_t header[] = {!ok, ok ? (uint64_t)st.st_size : 0};
    int sent = send_all(1, (unsigned char *)header, sizeof header);
    unsigned char buf[65536];
    size_t left = header[1];
    while (sent && left) {
        size_t chunk = left > sizeof buf ? sizeof buf : left;
        sent = exact(fileno(output), buf, chunk) && send_all(1, buf, chunk);
        left -= chunk;
    }
    fclose(output);
    return sent;
}

// A session fixes the target and export at startup. Only literal targets
// may be passed through to the compiler before --incremental.
static int arguments(int argc, char **argv) {
    if (argc == 2) return 1;
    if (argc < 3 || strcmp(argv[2], "--emit")) return 0;
    int at = 3;
    if (at < argc && strcmp(argv[at], "--lib")) {
        const char *t = argv[at++];
        if (strcmp(t, "--macos-arm64") && strcmp(t, "--macos-x64") &&
            strcmp(t, "--linux-x64") && strcmp(t, "--linux-x64-v3") &&
            strcmp(t, "--linux-arm64") && strcmp(t, "--windows-x64") &&
            strcmp(t, "--windows-arm64")) return 0;
    }
    return at == argc || (argc - at == 2 && !strcmp(argv[at], "--lib"));
}

int main(int argc, char **argv) {
    if (!arguments(argc, argv)) return 2;
    if (!fingerprint(argv[0], live_binary)) return 1;
    updates = live_shared(sizeof *updates);
    front = live_shared(sizeof *front);
    if (!updates || !front) return 1;
    parse_init();
    type_init();
    terms_init();
    unsigned char *source = malloc(INPUT_LIMIT);
    if (!source) return 1;
    for (;;) {
        uint64_t n;
        ssize_t got = read(0, &n, sizeof n);
        if (got < 0 && errno == EINTR) continue;
        if (!got) return 0;
        if (got < 0 || !exact(0, (unsigned char *)&n + got, sizeof n - got) ||
            !n || n > INPUT_LIMIT || !exact(0, source, n)) {
            fputs("fire: malformed resident request\n", stderr);
            return 1;
        }
        if (!request(argc, argv, source, (size_t)n)) {
            perror("fire: resident request");
            return 1;
        }
    }
}
