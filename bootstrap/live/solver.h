// An optional, private, non-forking Z3 process. Context allocations survive
// an edit, but declarations, assertions and replies do not. Each compiler
// child starts with empty prefix cursors. Its first script for each logic
// must start with the compiler's own (reset), just as for a fresh solver.
// Subsequent scripts and the interpretation of their replies stay in Fire.
//
// Use the same small Z3 ABI as Fire. The release kit may have the exact
// solver library without any development headers.
extern void *Z3_mk_config(void);
extern void Z3_del_config(void *);
extern void *Z3_mk_context(void *);
extern void Z3_set_error_handler(void *, void (*)(void *, int));
extern const char *Z3_eval_smtlib2_string(void *, const char *);

extern _Bool Z3_global_param_get(const char *, const char **);
extern void Z3_global_param_set(const char *, const char *);

enum { SOLVER_INT = 140, SOLVER_BV = 154, SOLVER_LIMIT = 4 * TEXT_LIMIT };
static int solver_fd = -1;
static pid_t solver_pid, compiler_pid;
static uint64_t solver_edit;

static int solver_quick, solver_retry;
static void *solver_integer;

static void *solver_context(uint64_t logic) {
    void *cfg = Z3_mk_config();
    void *ctx = Z3_mk_context(cfg);
    Z3_del_config(cfg);
    Z3_set_error_handler(ctx, NULL);
    if (logic == SOLVER_INT && solver_quick && compiler_pid && getpid() != compiler_pid)
        solver_integer = ctx;
    return ctx;
}

// Only a worker's private integer approximation may use simplex. Its
// process calls Z3 serially. Restore the global setting before the next
// call, especially any bit-vector fallback. Leave scripts and rlimits alone.
static const char *solver_eval(void *ctx, const char *script) {
    if (ctx != solver_integer) return Z3_eval_smtlib2_string(ctx, script);
    const char *key = "smt.arith.solver", *before;
    int change = !strncmp(script, "(reset)", 7) && Z3_global_param_get(key, &before) &&
                 before && !strcmp(before, "6");
    if (change) Z3_global_param_set(key, "2");
    const char *result = Z3_eval_smtlib2_string(ctx, script);
    if (change) Z3_global_param_set(key, "6");
    // smIv collapses both sat and unknown into zero. Only a complete sat
    // reply can replace the ordinary solver's zero in a worker record.
    solver_retry = !result || strcmp(result, "sat\n(:assertion-stack-levels 0)\n");
    return result;
}

uint64_t fire_solver_retry(void) { return solver_retry; }

// Only one main compiler runs at a time. All queries are synchronous.
// Kill the connection on any framing error, never parse a partial verdict.
typedef struct { uint64_t edit, logic, bytes; } SolverQuery;
static void solver_loop(int fd) {
    uint64_t active[2] = {0};
    void *contexts[2] = {NULL};
    unsigned char *script = NULL;
    size_t room = 0;
    const char *stats = getenv("FIRE_LIVE_SOLVER_STATS");
    for (;;) {
        SolverQuery q;
        if (!exact(fd, &q, sizeof q)) return;
        if (!q.edit || (q.logic != SOLVER_INT && q.logic != SOLVER_BV) ||
            !q.bytes || q.bytes > SOLVER_LIMIT) return;
        script = more(script, q.bytes + 1, &room, 1);
        if (!exact(fd, script, q.bytes)) return;
        script[q.bytes] = 0;
        int i = q.logic == SOLVER_BV;
        if (active[i] != q.edit) {
            if (q.edit < active[i] || q.bytes < 7 || memcmp(script, "(reset)", 7)) return;
            if (stats && !strcmp(stats, "1"))
                dprintf(2, "resident solver: %s %s edit=%llu\n", i ? "bv" : "int",
                        contexts[i] ? "reused" : "created", (unsigned long long)q.edit);
            if (!contexts[i]) contexts[i] = solver_context(q.logic);
            active[i] = q.edit;
        }
        const char *answer = Z3_eval_smtlib2_string(contexts[i], (const char *)script);
        if (!answer) return;
        uint64_t bytes = strlen(answer);
        if (bytes > SOLVER_LIMIT || !send_all(fd, (const unsigned char *)&bytes, sizeof bytes) ||
            !send_all(fd, (const unsigned char *)answer, bytes)) return;
    }
}

static void solver_detach(void) {
    solver_retry = 0;
    if (solver_fd >= 0) close(solver_fd);
    solver_fd = -1;
}

static void solver_stop(void) {
    if (solver_fd < 0) return;
    // shutdown also covers a descriptor still held by an exiting proof worker.
    shutdown(solver_fd, SHUT_RDWR);
    solver_detach();
    while (waitpid(solver_pid, NULL, 0) < 0 && errno == EINTR) {}
}

static void solver_prepare(void) {
    ++solver_edit;
    const char *quick = getenv("FIRE_LIVE_QUICK");
    solver_quick = quick && !strcmp(quick, "1");
    if (solver_fd >= 0) return;
    const char *enabled = getenv("FIRE_LIVE_SOLVER");
    if (!enabled || strcmp(enabled, "1")) return;

    // Keep the compiler's reserved descriptors 3 and 4 free. Failure before
    // the first query leaves the stock local solver path available.
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return;
    solver_fd = fcntl(pair[0], F_DUPFD_CLOEXEC, 5);
    close(pair[0]);
    if (solver_fd >= 0) {
        solver_pid = fork();
        if (!solver_pid) {
            solver_detach();
            close(0);
            close(1);
            signal(SIGPIPE, SIG_IGN);
            solver_loop(pair[1]);
            _exit(0);
        }
        if (solver_pid < 0) solver_detach();
    }
    close(pair[1]);
}

// A worker only has its local contexts. The reserved small integers stand
// for the two remote contexts, never pointers in the compiler child.
uint64_t fire_solver_context(uint64_t logic, uint64_t main_process) {
    if (!main_process || getpid() != compiler_pid) solver_detach();
    if (solver_fd >= 0 && (logic == SOLVER_INT || logic == SOLVER_BV)) return logic;
    return (uintptr_t)solver_context(logic);
}

static const char *ordinary_eval(uint64_t handle, const char *script) {
    if (handle != SOLVER_INT && handle != SOLVER_BV)
        return solver_eval((void *)(uintptr_t)handle, script);
    static unsigned char *reply;
    static size_t room;
    SolverQuery q = {solver_edit, handle, strlen(script)};
    uint64_t n;
    if (getpid() != compiler_pid || solver_fd < 0 || q.bytes > SOLVER_LIMIT ||
        !send_all(solver_fd, (const unsigned char *)&q, sizeof q) ||
        !send_all(solver_fd, (const unsigned char *)script, q.bytes) ||
        !exact(solver_fd, &n, sizeof n) || n > SOLVER_LIMIT) goto fail;
    reply = more(reply, n + 1, &room, 1);
    if (!exact(solver_fd, reply, n)) goto fail;
    reply[n] = 0;
    return (const char *)reply;
fail:
    fputs("fire: resident solver disconnected or sent an invalid reply\n", stderr);
    _exit(1);
}

#include "witness.h"
