// Keep a pristine copy of the linked Fire compiler in this foreground process.
// Each edit gets copy-on-write compiler and helper state, so a syntax error,
// an early sys_exit or a failed solver cannot leave a half-reset arena. Only
// complete requests publish answers to the next edit's in-memory table.
#define _DEFAULT_SOURCE 1
#define _DARWIN_C_SOURCE 1
#define FIRE_LIVE 1
#define FIRE_LIVE_SITE_KEYS 1
#include "../proofcache.c"
#include <sys/mman.h>

enum { SLOTS = 65536, PROBES = 8, INPUT_LIMIT = 1114113, OBJECT_LIMIT = 128 * 1024 * 1024 };
// Successful requests exchange immutable front-end snapshots with the next
// compiler child. Server and compiler have the same address space layout,
// but no checkpoint relies on an allocation made in a previous child.
static struct Front { uint64_t parsed, typed, proved; } *front;
// Make the inherited front-end snapshots inaccessible to a predictor.
static struct { void *base; size_t size; } shared_regions[16];
static size_t shared_count;
static void *live_shared(size_t bytes) {
    if (shared_count == sizeof shared_regions / sizeof *shared_regions) return NULL;
    void *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANON, -1, 0);
    if (p == MAP_FAILED) return NULL;
    shared_regions[shared_count].base = p;
    shared_regions[shared_count++].size = bytes;
    return p;
}

#include "parse.h"
#include "type.h"
#include "terms.h"
#include "solver.h"

static Answer cache[SLOTS];
static int populated, batch_hit;

// Only the inherited, immutable table is common to the parent and all
// workers. SQLite and the optional worker exchange are deliberately local.
uint64_t fire_batch_hit(void) { return batch_hit; }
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
// Latch the decision before forking. A nonempty table may still belong
// to an unrelated revision with no reusable proof prefix.
uint64_t fire_batch_ready(void) { return populated && live_hits() != 0; }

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
#include "slice.h"
#include "share.h"
#include "sites.h"

static _Noreturn void bad_reply(void) {
    fputs("fire: invalid resident proof protocol\n", stderr);
    _exit(1);
}

uint64_t fire_live_begin(void) {
    compiler_pid = getpid();
    const char *use_slice = getenv("FIRE_LIVE_SLICE");
    const char *trace_slice = getenv("FIRE_LIVE_SLICE_STATS");
    slice.enabled = use_slice && !strcmp(use_slice, "1");
    slice.report = trace_slice && !strcmp(trace_slice, "1");
    if (solver_fd >= 0) signal(SIGPIPE, SIG_IGN);
    if (!exact(1, identity, sizeof identity) || !exact(1, &enabled, 1)) bad_reply();
    share_begin();
    const char *probe = getenv("FIRE_LIVE_WITNESS");
    witness.active = probe && !strcmp(probe,"1") && !solver_quick;
    // Projection and worker arithmetic can change solver effort under
    // resource limits. Keep receipts distinct for each solver policy.
    unsigned char policy = slice.enabled | (solver_quick ? 2 : 0) | (witness.active ? 4 : 0);
    const char *dispatch = getenv("FIRE_LIVE_QUEUE");
    if (dispatch && !strcmp(dispatch,"1")) policy |= 8;
    if (policy) {
        unsigned char tagged[sizeof identity + 1] = {policy};
        memcpy(tagged + 1, identity, sizeof identity);
        if (!SHA256(tagged, sizeof tagged, identity)) bad_reply();
    }
    return 0;
}

uint64_t fire_live_ask(const unsigned char *base, uint64_t length,
                       const unsigned char *query, uint64_t size, uint64_t mode, uint64_t worker) {
    batch_hit = 0;
    slice.keyed = 0;
    share.pending = 0;
    if (worker) solver_detach();
    if (worker && (!enabled || !populated)) return 0;
    if (length < context_sent || length > TEXT_LIMIT || !size || size > TEXT_LIMIT ||
        query != base + length || size > TEXT_LIMIT - length) bad_reply();
    usable = usable && commands(base + context_sent, length - context_sent);
    context_sent = length;
    struct { uint64_t added, size, keyed; Digest key; } request = {0, sizeof(Digest), 0, {0}};
    request.keyed = make_key(identity, mode, query, size, request.key);
    slice.keyed = request.keyed;
    if (enabled && request.keyed) {
        Answer *item = slot(request.key);
        if (item && item->answer) {
            batch_hit = 1;
            if (!worker) ++updates->hits;
            return item->answer;
        }
        // Workers repeat optional integer checks and loop guesses while
        // walking other groups. Mandatory checks keep their original path.
        if (share.enabled && (mode == 20000 || mode == 20001)) {
            if (worker) {
                unsigned answer = share_lookup(request.key);
                if (answer) return answer;
            }
            memcpy(share.key, request.key, sizeof share.key);
            share.mode = mode;
            share.pending = 1;
        }
    }
    if (worker) {
        unsigned char answer = request.keyed ? site_lookup(request.key, 1) : 0;
        if (answer) batch_hit = 1;
        return answer;
    }
    unsigned char result;
    if (!send_all(1, (unsigned char *)&request, sizeof request) ||
        !exact(1, &result, 1) || result > REFUTED) bad_reply();
    if (request.keyed && enabled && site_pending) {
        unsigned char answer = site_lookup(request.key, 0);
        if (!result && answer) {
            // Complete the outstanding proofTell using the ordinary key.
            if (!send_all(1, &answer, 1)) bad_reply();
            ++site_hits;
            batch_hit = 1;
            return answer;
        }
    }
    return result;
}

// Input is a length-delimited snapshot, never a filename or compiler flags.
// Status 3 can only start a private link. The actual object (0 or 2)
// always requires successful completion of the checked compiler.
static int send_object(FILE *output, uint64_t status) {
    struct stat st;
    if (fstat(fileno(output), &st) || st.st_size < 0 || st.st_size > OBJECT_LIMIT ||
        (status == 3 && !st.st_size) || lseek(fileno(output), 0, SEEK_SET) != 0)
        return status == 3; // Discard an unusable guess before sending any frame.
    uint64_t header[] = {status, status == 1 ? 0 : (uint64_t)st.st_size};
    if (!send_all(1, (unsigned char *)header, sizeof header)) return 0;
    unsigned char buf[65536];
    size_t left = header[1];
    while (left) {
        size_t chunk = left > sizeof buf ? sizeof buf : left;
        if (!exact(fileno(output), buf, chunk) || !send_all(1, buf, chunk)) return 0;
        left -= chunk;
    }
    return 1;
}

// A driver opting in with the high bit may receive a provisional object
// (status 2). The final byte confirms the helper's exit and snapshot commit.
// Without a readiness signal the original one-frame protocol applies.
#define EARLY_OBJECT (UINT64_C(1) << 63)
#define PREDICT_OBJECT (UINT64_C(1) << 62)
#include "ahead.h"
static int request(int argc, char **argv, const unsigned char *source, size_t n, int early, int predict) {
    solver_prepare();
    FILE *input = tmpfile(), *output = tmpfile();
    if (!input || !output || fwrite(source, 1, n, input) != n || fseek(input, 0, SEEK_SET)) return 0;
    updates->count = updates->hits = 0;
    memset(front, 0, sizeof *front);
    parse_reset();
    type_reset();
    terms_reset();
    if (site_pending) site_pending->count = 0;
    int notice[2];
    early = early && !pipe(notice);
    if (early && predict) preview_prepare();
    pid_t pid = fork();
    if (pid < 0) return 0;
    if (!pid) {
        if (early) {
            close(notice[0]);
            live_notify = notice[1];
            if (preview.object) close(preview.pipe[0]);
        }
        if (dup2(fileno(input), 0) < 0 || dup2(fileno(output), 1) < 0) _exit(1);
        fclose(input);
        fclose(output);
        _exit(compile_once(argc, argv));
    }
    fclose(input);
    int staged = 0, sent = 1;
    if (early) {
        close(notice[1]);
        if (preview.object) sent = preview_send(notice[0]);
        char mark;
        staged = exact(notice[0], &mark, 1) && mark == 'R';
        close(notice[0]);
        if (staged && sent) sent = send_object(output, 2);
    }
    int status;
    while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) return 0;
    int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
    // A failed child could have left an incomplete request or unread reply.
    if (!ok) solver_stop();
    if (ok) {
        accept_batch();
        sites_accept();
        parse_accept();
        type_accept();
        terms_accept();
    }
    const char *detail = getenv("FIRE_CACHE_STATS");
    if (detail && !strcmp(detail, "1"))
        fprintf(stderr, "front cache: parsed=%llu typed=%llu proved=%llu\n",
                (unsigned long long)front->parsed, (unsigned long long)front->typed,
                (unsigned long long)front->proved);
    unsigned char failed = !ok;
    if (staged) sent = sent && send_all(1, &failed, 1);
    else sent = send_object(output, failed);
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
    sites_init();
    const char *pipeline = getenv("FIRE_LIVE_OVERLAP");
    int allow_early = argc > 2 && pipeline && !strcmp(pipeline, "1");
    const char *ahead = getenv("FIRE_LIVE_AHEAD");
    int allow_predict = argc == 3 && ahead && !strcmp(ahead, "1");
    unsigned char *source = malloc(INPUT_LIMIT);
    if (!source) return 1;
    for (;;) {
        uint64_t n;
        ssize_t got = read(0, &n, sizeof n);
        if (got < 0 && errno == EINTR) continue;
        if (!got) { solver_stop(); return 0; }
        int header = got > 0 && exact(0, (unsigned char *)&n + got, sizeof n - got);
        int early = header && allow_early && (n & EARLY_OBJECT);
        if (early) n ^= EARLY_OBJECT;
        int predict = early && allow_predict && (n & PREDICT_OBJECT);
        if (predict) n ^= PREDICT_OBJECT;
        if (!header || !n || n > INPUT_LIMIT || !exact(0, source, n)) {
            solver_stop();
            fputs("fire: malformed resident request\n", stderr);
            return 1;
        }
        if (!request(argc, argv, source, (size_t)n, early, predict)) {
            perror("fire: resident request");
            solver_stop();
            return 1;
        }
    }
}

uint64_t fire_slice_report(void) {
    share_report();
    const char *detail = getenv("FIRE_LIVE_SITE_STATS");
    if (detail && !strcmp(detail, "1")) fprintf(stderr, "resident sites: reused=%u\n", site_hits);
    if (slice.report) fprintf(stderr, "resident slice: enabled=%d original=%zu sent=%zu\n",
                              slice.enabled, slice.bytes, slice.sent);
    return 0;
}

#include "queue.h"
