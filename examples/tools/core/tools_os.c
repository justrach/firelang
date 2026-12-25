// Minimal audited C11 OS-syscall runtime for Files.* / #eval tools.* library ops.
// ZERO assembly, ZERO business logic, ZERO cJSON: matching, scanning, formatting,
// JSON, and column sums execute inside Z3-proved checked Fire (--lib) functions.
// This file may wrap open/read/write/close, threads, and allocation only.
// It is NOT linked into hbench kernels or examples/tools/pure/* drop-in CLIs
// (AGENTS.md rules 2, 7, 10). Standalone binaries use runtime/os.c, heap.c, float.c.

#ifdef __APPLE__
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE
#endif
#else
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#endif

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>

#ifdef __APPLE__
#include <dispatch/dispatch.h>
#include <os/lock.h>
#include <sys/attr.h>
typedef os_unfair_lock fire_mutex_t;
#define FIRE_MUTEX_INITIALIZER OS_UNFAIR_LOCK_INIT
#define fire_mutex_init(m) (*(m) = OS_UNFAIR_LOCK_INIT)
#define fire_mutex_lock(m) os_unfair_lock_lock(m)
#define fire_mutex_unlock(m) os_unfair_lock_unlock(m)
#define fire_mutex_destroy(m) ((void)(m))
#else
#include <pthread.h>
#include <sys/syscall.h>
typedef pthread_mutex_t fire_mutex_t;
#define FIRE_MUTEX_INITIALIZER PTHREAD_MUTEX_INITIALIZER
#define fire_mutex_init(m) pthread_mutex_init((m), NULL)
#define fire_mutex_lock(m) pthread_mutex_lock(m)
#define fire_mutex_unlock(m) pthread_mutex_unlock(m)
#define fire_mutex_destroy(m) pthread_mutex_destroy(m)
#endif

#define FIRE_MAYBE_UNUSED __attribute__((unused))

typedef struct { uint64_t value; uint64_t ok; } FireResult;
typedef struct { const uint8_t *ptr; uint64_t len; } FireBytes;
typedef struct { uint8_t *ptr; uint64_t len; } FireMutBytes;
typedef struct { const uint32_t *ptr; uint64_t len; } FireWords;
typedef struct { uint32_t *ptr; uint64_t len; } FireMutWords;
typedef struct { uint64_t *ptr; uint64_t len; } FireAtomicWords;
typedef struct { uint64_t length; uint64_t error; uint64_t words[]; } FireBuffer;

typedef struct {
    int lib_mode;
    uint64_t err_code; // Files.*: 5=Missing, 6=Denied, 7=Invalid, 8=Failure
} FireFault;

static FIRE_MAYBE_UNUSED uint64_t fire_check(FireResult r, FireFault *flt) {
    if (r.ok) return r.value;
    if (flt && flt->lib_mode) {
        if (flt->err_code == 0) flt->err_code = 8;
        return 0;
    }
    fprintf(stderr, "fire runtime invariant failed\n");
    exit(2);
}

static FIRE_MAYBE_UNUSED int fire_fail_code(FireFault *flt, uint64_t code) {
    if (flt && flt->lib_mode) {
        if (flt->err_code == 0) flt->err_code = code;
        return 1;
    }
    return 0;
}

static FIRE_MAYBE_UNUSED uint64_t fire_errno_code(int e) {
    if (e == ENOENT) return 5;
    if (e == EPERM || e == EACCES || e == ENOTDIR || e == EISDIR || e == ELOOP) return 6;
    return 8;
}

static FIRE_MAYBE_UNUSED void *xmalloc(size_t n) {
    void *p = malloc(n ? n : 1);
    if (!p) { fprintf(stderr, "out of memory\n"); exit(2); }
    return p;
}

static FIRE_MAYBE_UNUSED void *xcalloc(size_t count, size_t sz) {
    void *p = calloc(count ? count : 1, sz ? sz : 1);
    if (!p) { fprintf(stderr, "out of memory\n"); exit(2); }
    return p;
}

static FIRE_MAYBE_UNUSED void *xrealloc(void *p, size_t n) {
    void *q = realloc(p, n ? n : 1);
    if (!q) { fprintf(stderr, "out of memory\n"); exit(2); }
    return q;
}

static FIRE_MAYBE_UNUSED int write_all(int fd, const void *buf, size_t n, const char *die_msg) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t left = n;
    while (left > 0) {
        ssize_t w = write(fd, p, left);
        if (w < 0) {
            if (errno == EINTR) continue;
            if (die_msg) { fprintf(stderr, "%s\n", die_msg); exit(2); }
            return -1;
        }
        if (w == 0) {
            if (die_msg) { fprintf(stderr, "%s\n", die_msg); exit(2); }
            return -1;
        }
        p += (size_t)w;
        left -= (size_t)w;
    }
    return 0;
}

static FIRE_MAYBE_UNUSED void write_clean_bytes(int fd, const uint8_t *s, size_t n, int keep_tab) {
    uint8_t tmp[512];
    size_t i = 0;
    while (i < n) {
        size_t chunk = n - i;
        if (chunk > sizeof(tmp)) chunk = sizeof(tmp);
        for (size_t k = 0; k < chunk; k++) {
            uint8_t c = s[i + k];
            if ((c < 32 && !(keep_tab && c == '\t')) || c >= 127) c = '?';
            tmp[k] = c;
        }
        write_all(fd, tmp, chunk, NULL);
        i += chunk;
    }
}

static FIRE_MAYBE_UNUSED int write_u64_nl(int fd, uint64_t v) {
    char buf[32];
    int n = snprintf(buf, sizeof(buf), "%llu\n", (unsigned long long)v);
    if (n <= 0 || (size_t)n >= sizeof(buf)) {
        fprintf(stderr, "tools: write failed\n");
        exit(2);
    }
    return write_all(fd, buf, (size_t)n, "tools: write failed");
}

static FIRE_MAYBE_UNUSED uint64_t nproc_bounded(uint64_t cap) {
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    if (n <= 0 || n > 64) return cap < 8 ? cap : 8;
    return (uint64_t)n > cap ? cap : (uint64_t)n;
}

static FIRE_MAYBE_UNUSED int pread_exact(int fd, uint8_t *buf, size_t n, uint64_t offset) {
    size_t got = 0;
    while (got < n) {
        ssize_t r = pread(fd, buf + got, n - got, (off_t)(offset + got));
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        got += (size_t)r;
    }
    return 0;
}

static FIRE_MAYBE_UNUSED void raise_nofile(void) {
    struct rlimit rl;
    if (getrlimit(RLIMIT_NOFILE, &rl) == 0) {
        rlim_t want = (rl.rlim_max < 4096) ? rl.rlim_max : 4096;
        if (rl.rlim_cur < 512 && rl.rlim_cur < want) {
            rl.rlim_cur = want;
            setrlimit(RLIMIT_NOFILE, &rl);
        }
    }
}

typedef struct {
    void (*fn)(void *ctx, size_t idx);
    void *ctx;
} FireParJob;

#ifdef __APPLE__
static void fire_dispatch_tramp(void *raw, size_t idx) {
    FireParJob *j = (FireParJob *)raw;
    j->fn(j->ctx, idx);
}
#else
typedef struct {
    void (*fn)(void *ctx, size_t idx);
    void *ctx;
    size_t idx;
} FirePthreadArg;

static void *fire_pthread_tramp(void *raw) {
    FirePthreadArg *a = (FirePthreadArg *)raw;
    a->fn(a->ctx, a->idx);
    return NULL;
}
#endif

static FIRE_MAYBE_UNUSED void fire_parallel_run(size_t count, void *ctx, void (*fn)(void *ctx, size_t idx)) {
    if (count == 0) return;
    if (count == 1) { fn(ctx, 0); return; }
#ifdef __APPLE__
    FireParJob job = { fn, ctx };
    dispatch_apply_f(count, dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0), &job, fire_dispatch_tramp);
#else
    if (count > 64) count = 64;
    pthread_t tids[64];
    FirePthreadArg args[64];
    for (size_t i = 1; i < count; i++) {
        args[i].fn = fn;
        args[i].ctx = ctx;
        args[i].idx = i;
        if (pthread_create(&tids[i], NULL, fire_pthread_tramp, &args[i]) != 0) {
            for (size_t k = i; k < count; k++) fn(ctx, k);
            count = i;
            break;
        }
    }
    fn(ctx, 0);
    for (size_t i = 1; i < count; i++) pthread_join(tids[i], NULL);
#endif
}

enum { PARALLEL_OPEN_LIMIT = 128 };

static int open_components(const char *path, size_t path_len, int want_dir, FireFault *flt) {
    if (path_len > 1023 || (path_len == 0 && !want_dir)) {
        fire_fail_code(flt, 6);
        return -1;
    }
    if (path_len == 0) {
        fire_fail_code(flt, 6);
        return -1;
    }
    if (want_dir && path_len == 1 && path[0] == '.') {
        int fd = open(".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
        if (fd < 0) fire_fail_code(flt, fire_errno_code(errno));
        return fd;
    }
    char *copy = xmalloc(path_len + 1);
    memcpy(copy, path, path_len);
    copy[path_len] = '\0';

    int dir_oflags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW;
    int file_oflags = O_RDONLY | O_NOFOLLOW | O_NONBLOCK;
    int parent = AT_FDCWD;
    char *cur = copy;
    int out_fd = -1;
    for (;;) {
        char *slash = strchr(cur, '/');
        if (slash) *slash = '\0';
        if (cur[0] == '\0' || cur[0] == '.') {
            if (parent != AT_FDCWD) close(parent);
            free(copy);
            fire_fail_code(flt, 6);
            return -1;
        }
        int flags = (want_dir || slash != NULL) ? dir_oflags : file_oflags;
        int fd = openat(parent, cur, flags);
        int err = (fd < 0) ? errno : 0;
        if (parent != AT_FDCWD && close(parent) != 0) {
            if (fd >= 0) close(fd);
            free(copy);
            fire_fail_code(flt, 8);
            return -1;
        }
        if (fd < 0) {
            free(copy);
            fire_fail_code(flt, fire_errno_code(err));
            return -1;
        }
        if (!slash) { out_fd = fd; break; }
        parent = fd;
        cur = slash + 1;
    }
    free(copy);
    if (!want_dir) {
        struct stat st;
        if (fstat(out_fd, &st) != 0) {
            close(out_fd);
            fire_fail_code(flt, 8);
            return -1;
        }
        if (!S_ISREG(st.st_mode)) {
            close(out_fd);
            fire_fail_code(flt, 6);
            return -1;
        }
    }
    return out_fd;
}

static FIRE_MAYBE_UNUSED int pinned_open(const char *path, size_t path_len, int want_dir, FireFault *flt) {
    // Opening a child while its parent stays pinned costs an extra descriptor.
    // Under a low limit, share that extra slot across concurrent Files calls.
    static fire_mutex_t pin = FIRE_MUTEX_INITIALIZER;
    struct rlimit rl;
    if (flt && flt->lib_mode && memchr(path, '/', path_len) &&
        getrlimit(RLIMIT_NOFILE, &rl) == 0 && rl.rlim_cur < PARALLEL_OPEN_LIMIT) {
        fire_mutex_lock(&pin);
        int fd = open_components(path, path_len, want_dir, flt);
        fire_mutex_unlock(&pin);
        return fd;
    }
    return open_components(path, path_len, want_dir, flt);
}

#ifdef FIRE_TOOLS_RUNTIME
static FIRE_MAYBE_UNUSED FireBuffer *make_fire_pair(uint64_t val, uint64_t err) {
    FireBuffer *p = (FireBuffer *)xcalloc(1, sizeof(FireBuffer) + 2 * sizeof(uint64_t));
    p->length = 2;
    p->error = 0;
    p->words[0] = (err == 0) ? val : 0;
    p->words[1] = err;
    return p;
}

// kind: 0=path (Denied on error), 1=literal (Invalid), 2=name/filter (Invalid)
static FIRE_MAYBE_UNUSED char *view_extract(const FireBuffer *view, size_t max_len, int kind, FireFault *flt, size_t *out_len) {
    uint64_t fail_code = (kind == 0) ? 6 : 7;
    if (!view || view->length > max_len) {
        fire_fail_code(flt, fail_code);
        return NULL;
    }
    size_t n = (size_t)view->length;
    char *s = (char *)xmalloc(n + 1);
    for (size_t i = 0; i < n; i++) {
        uint64_t w = view->words[i];
        int ok = (w <= 255) &&
                 (kind == 0 ? (w >= 32 && w != 127) : (kind == 1 ? (w != 10) : (w != 0)));
        if (!ok) {
            free(s);
            fire_fail_code(flt, fail_code);
            return NULL;
        }
        s[i] = (char)(uint8_t)w;
    }
    s[n] = '\0';
    *out_len = n;
    return s;
}

static FIRE_MAYBE_UNUSED int tools_open_checked(const char *path, int want_dir) {
    if (fflush(NULL) != 0) { fprintf(stderr, "tools: cannot flush output\n"); exit(2); }
    FireFault flt = { 0, 0 };
    if (want_dir && strcmp(path, ".") == 0) {
        int fd = open(".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
        if (fd < 0) { fprintf(stderr, "tools: cannot open working directory\n"); exit(2); }
        return fd;
    }
    size_t plen = strlen(path);
    int fd = pinned_open(path, plen, want_dir, &flt);
    if (fd < 0) { fprintf(stderr, "tools: cannot open path or follow symbolic link\n"); exit(2); }
    return fd;
}
#endif

// ============================================================================
// GREP SECTION
// ============================================================================
#if defined(FIRE_TOOLS_OP_COUNT) || defined(FIRE_TOOLS_OP_LINES)
extern FireResult fire_grep_count(const FireBytes *buf, const FireBytes *pat, uint64_t endOff);
extern FireResult fire_grep_complete(const FireBytes *buf, uint64_t kept, uint64_t total);

static int grep_stream_count(int fd, const uint8_t *pat, size_t pat_len, uint64_t *hits_out, FireFault *flt) {
    size_t cap = 262144;
    uint8_t *buf = (uint8_t *)xmalloc(cap);
    FireBytes p = { pat, (uint64_t)pat_len };
    size_t kept = 0;
    uint64_t hits = 0;
    for (;;) {
        if (kept == cap) {
            if (cap >= (1ULL << 60)) { free(buf); fprintf(stderr, "fgrep: line too long\n"); exit(2); }
            cap *= 2;
            buf = (uint8_t *)xrealloc(buf, cap);
        }
        size_t room = (cap - kept > 262144) ? 262144 : (cap - kept);
        ssize_t got = read(fd, buf + kept, room);
        if (got < 0) {
            if (errno == EINTR) continue;
            int e = errno;
            free(buf);
            fire_fail_code(flt, fire_errno_code(e));
            return -1;
        }
        size_t total = kept + (size_t)got;
        size_t end = (size_t)total;
        if (got > 0) {
            FireBytes b = { buf, (uint64_t)total };
            FireResult r = fire_grep_complete(&b, (uint64_t)kept, (uint64_t)total);
            end = (size_t)fire_check(r, flt);
            if (flt && flt->lib_mode && flt->err_code) { free(buf); return -1; }
        }
        if (end > 0) {
            FireBytes b = { buf, (uint64_t)end };
            FireResult r = fire_grep_count(&b, &p, (uint64_t)end);
            hits += fire_check(r, flt);
            if (flt && flt->lib_mode && flt->err_code) { free(buf); return -1; }
        }
        if (got == 0) break;
        kept = total - end;
        if (kept > 0 && end > 0) memmove(buf, buf + end, kept);
    }
    free(buf);
    *hits_out = hits;
    return 0;
}
#endif

// ============================================================================
// AWK SECTION
// ============================================================================
#if defined(FIRE_TOOLS_OP_SUM) || defined(FIRE_TOOLS_OP_COLUMN)
extern FireResult fire_awk_build_tile(const FireBytes *buf, FireMutBytes *clsOut, FireAtomicWords *st, uint64_t sep, uint64_t col);
extern FireResult fire_awk_sum(const FireBytes *buf, const FireBytes *cls, FireAtomicWords *st, uint64_t sep, uint64_t col, uint64_t eof);

/* Sequential pread of one regular file. Matching/summing stay in Fire; C only
 * issues pread(2). No nproc fan-out, no newline splitting across workers. */
static int awk_pread_sum(int fd, uint64_t sep, uint64_t col, uint64_t *total_out, FireFault *flt) {
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) return -1;
    uint64_t size = (uint64_t)st.st_size;
    if (size > (uint64_t)INT64_MAX) return -1;
    size_t cap = 131072;
#ifdef __APPLE__
    uint8_t sbuf[131072];
    int heap_buf = 0;
    uint8_t *buf = sbuf;
#else
    int heap_buf = 1;
    uint8_t *buf = (uint8_t *)xmalloc(cap);
#endif
    uint8_t cls[4096];
    uint64_t st_words[11] = { 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0 };
    FireAtomicWords st_a = { st_words, 11 };
    size_t kept = 0;
    int has_tile = 0;
    uint64_t pos = 0;

    while (pos < size) {
        size_t want = (size - pos > (uint64_t)(cap - kept)) ? (cap - kept) : (size_t)(size - pos);
        if (pread_exact(fd, buf + kept, want, pos) != 0) {
            if (heap_buf) free(buf);
            fire_fail_code(flt, 8);
            return -1;
        }
        pos += (uint64_t)want;
        size_t total = kept + want;
        if (!has_tile && total > 0) {
            FireBytes b = { buf, (uint64_t)total };
            FireMutBytes co = { cls, 4096 };
            FireResult tr = fire_awk_build_tile(&b, &co, &st_a, sep, col);
            if (!tr.ok) {
                if (heap_buf) free(buf);
                fire_fail_code(flt, 8);
                return -1;
            }
            has_tile = (tr.value != 0);
        }
        st_words[0] = 0;
        st_words[2] = 0;
        FireBytes b = { buf, (uint64_t)total };
        FireBytes c = { cls, (has_tile && st_words[6] <= 4096) ? st_words[6] : 0 };
        FireResult sr = fire_awk_sum(&b, &c, &st_a, sep, col, (pos >= size) ? 1 : 0);
        if (!sr.ok || sr.value != 0 || st_words[2] != 0) {
            if (heap_buf) free(buf);
            fire_fail_code(flt, 7);
            return -1;
        }
        size_t consumed = (size_t)st_words[0];
        if (consumed == 0 && pos < size) {
            if (total == cap) {
                if (cap >= (1ULL << 30)) {
                    if (heap_buf) free(buf);
                    fire_fail_code(flt, 8);
                    return -1;
                }
                size_t next_cap = cap * 2;
                if (heap_buf) {
                    buf = (uint8_t *)xrealloc(buf, next_cap);
                } else {
                    uint8_t *nb = (uint8_t *)xmalloc(next_cap);
                    memcpy(nb, buf, total);
                    buf = nb;
                    heap_buf = 1;
                }
                cap = next_cap;
            }
            kept = total;
            continue;
        }
        kept = total - consumed;
        if (kept > 0 && consumed > 0) memmove(buf, buf + consumed, kept);
    }
    *total_out = st_words[4];
    if (heap_buf) free(buf);
    return 0;
}

static int awk_stream_exec(int fd, uint64_t sep, uint64_t col, FireFault *flt, uint64_t *sum_out) {
    size_t cap = 65536;
#ifdef __APPLE__
    uint8_t sbuf[65536];
    int heap_buf = 0;
    uint8_t *buf = sbuf;
#else
    int heap_buf = 1;
    uint8_t *buf = (uint8_t *)xmalloc(cap);
#endif
    uint8_t cls[4096];
    uint64_t st_words[11] = { 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0 };
    FireAtomicWords st_a = { st_words, 11 };
    size_t kept = 0;
    int has_tile = 0;

    for (;;) {
        if (kept == cap) {
            if (cap >= (1ULL << 60)) {
                if (heap_buf) free(buf);
                fprintf(stderr, "fawk: line too long\n");
                exit(2);
            }
            size_t next_cap = cap * 2;
            if (heap_buf) {
                buf = (uint8_t *)xrealloc(buf, next_cap);
            } else {
                uint8_t *nb = (uint8_t *)xmalloc(next_cap);
                memcpy(nb, buf, kept);
                buf = nb;
                heap_buf = 1;
            }
            cap = next_cap;
        }
        ssize_t got = -1;
        for (;;) {
            got = read(fd, buf + kept, cap - kept);
            if (got < 0 && errno == EINTR) continue;
            break;
        }
        if (got < 0) {
            if (heap_buf) free(buf);
            if (fire_fail_code(flt, 8)) return -1;
            fprintf(stderr, "fawk: read error\n");
            exit(2);
        }
        size_t total = kept + (size_t)got;
        uint64_t eof = (got == 0) ? 1 : 0;
        if (total > 0 && !has_tile && !eof) {
            FireBytes b = { buf, (uint64_t)total };
            FireMutBytes co = { cls, 4096 };
            has_tile = (fire_check(fire_awk_build_tile(&b, &co, &st_a, sep, col), flt) != 0);
            if (flt && flt->lib_mode && flt->err_code) {
                if (heap_buf) free(buf);
                return -1;
            }
        }
        st_words[0] = 0;
        st_words[2] = 0;
        if (total > 0) {
            FireBytes b = { buf, (uint64_t)total };
            FireBytes c = { cls, (has_tile && st_words[6] <= 4096) ? st_words[6] : 0 };
            uint64_t rc = fire_check(fire_awk_sum(&b, &c, &st_a, sep, col, eof), flt);
            if (flt && flt->lib_mode && flt->err_code) {
                if (heap_buf) free(buf);
                return -1;
            }
            if (rc != 0 || st_words[2] != 0) {
                uint64_t e = st_words[2];
                uint64_t ln = st_words[3];
                if (heap_buf) free(buf);
                if (fire_fail_code(flt, 7)) return -1;
                if (e == 1) fprintf(stderr, "fawk: unexpected NUL in text input\n");
                else if (e == 2) fprintf(stderr, "fawk: line %llu: expected unsigned decimal digits\n", (unsigned long long)ln);
                else if (e == 3) fprintf(stderr, "fawk: line %llu: u64 field overflow\n", (unsigned long long)ln);
                else fprintf(stderr, "fawk: line %llu: u64 sum overflow\n", (unsigned long long)ln);
                exit(2);
            }
        }
        if (eof) break;
        size_t consumed = (size_t)st_words[0];
        kept = total - consumed;
        if (kept > 0 && consumed > 0) memmove(buf, buf + consumed, kept);
    }
    *sum_out = st_words[4];
    if (heap_buf) free(buf);
    return 0;
}
#endif

// ============================================================================
// JQ SECTION
// ============================================================================
#if defined(FIRE_TOOLS_OP_SELECT) || defined(FIRE_TOOLS_OP_JCOUNT) || defined(FIRE_TOOLS_OP_JSUM)
extern FireResult fire_jq_filter(const FireBytes *filt, FireMutWords *steps, FireAtomicWords *st);
extern FireResult fire_jq_parse(const FireBytes *json, FireMutWords *nodes, FireMutBytes *strings, FireAtomicWords *st);
extern FireResult fire_jq_eval(const FireBytes *filt, const FireWords *steps, const FireWords *nodes,
                               const FireBytes *strings, FireMutBytes *out, FireAtomicWords *st, uint64_t evalMode);
#ifdef FIRE_TOOLS_OP_SELECT
extern FireResult fire_jq_build_prefix(const FireBytes *filt, const FireWords *steps, FireMutBytes *prefOut, FireAtomicWords *st);
extern FireResult fire_jq_raw_fast(const FireBytes *json, const FireBytes *filt, const FireWords *steps,
                                   const FireBytes *pref, FireMutBytes *out, FireAtomicWords *st);
#endif

static const char *jq_err_msg(uint64_t code) {
    switch (code) {
        case 1: return "fjq: filter must begin with '.'";
        case 2: return "fjq: filter exceeds 4096 bytes";
        case 3: return "fjq: filter exceeds 64 steps";
        case 4: return "fjq: expected a key after '.'";
        case 5: return "fjq: expected .key, [index] or []";
        case 6: return "fjq: invalid array index";
        case 7: return "fjq: invalid JSON";
        case 8: return "fjq: NUL in JSON string";
        case 9: return "fjq: number out of range";
        case 10: return "fjq: JSON nesting exceeds 64";
        case 11: return "fjq: expected an object";
        case 12: return "fjq: missing key";
        case 13: return "fjq: expected an array";
        case 14: return "fjq: index out of range";
        case 15: return "fjq: invalid number";
        default: return "fjq: input error";
    }
}

static int jq_fail(FireFault *flt, uint64_t code) {
    if (fire_fail_code(flt, 7)) return -1;
    fprintf(stderr, "%s\n", jq_err_msg(code));
    exit(2);
}

static uint8_t *jq_read_all(int fd, size_t *len_out, FireFault *flt) {
    const size_t max_bytes = 1048576;
    struct stat st;
    size_t cap = 65536;
    int is_reg = 0;
    if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode)) {
        if (st.st_size < 0 || (uint64_t)st.st_size > max_bytes) {
            if (fire_fail_code(flt, 7)) return NULL;
            fprintf(stderr, "fjq: input exceeds 1 MiB\n");
            exit(2);
        }
        is_reg = 1;
        cap = (size_t)st.st_size + 1;
        if (cap < 256) cap = 256;
    }
    uint8_t *buf = (uint8_t *)xmalloc(cap);
    size_t used = 0;
    for (;;) {
        if (used == cap) {
            if (cap > max_bytes) {
                free(buf);
                if (fire_fail_code(flt, 7)) return NULL;
                fprintf(stderr, "fjq: input exceeds 1 MiB\n");
                exit(2);
            }
            size_t next = cap * 2;
            if (next > max_bytes + 1) next = max_bytes + 1;
            cap = next;
            buf = (uint8_t *)xrealloc(buf, cap);
        }
        ssize_t got = read(fd, buf + used, cap - used);
        if (got < 0) {
            if (errno == EINTR) continue;
            int e = errno;
            free(buf);
            if (fire_fail_code(flt, fire_errno_code(e))) return NULL;
            fprintf(stderr, "fjq: read error\n");
            exit(2);
        }
        if (got == 0) break;
        used += (size_t)got;
        if (used > max_bytes) {
            free(buf);
            if (fire_fail_code(flt, 7)) return NULL;
            fprintf(stderr, "fjq: input exceeds 1 MiB\n");
            exit(2);
        }
        if (is_reg && used == (size_t)st.st_size && used < cap) break;
    }
    *len_out = used;
    return buf;
}

static int jq_exec_fd_parsed(int fd, const uint8_t *filt, size_t flen, uint32_t *steps,
                              uint64_t *st_words, uint64_t eval_mode, int allow_fast,
                              FireFault *flt, uint64_t *val_out) {
    (void)allow_fast;
    FireAtomicWords st_a = { st_words, 12 };
    FireBytes filt_s = { filt ? filt : (const uint8_t *)"", (uint64_t)flen };
    FireWords steps_c = { steps, 195 };

    size_t jlen = 0;
    uint8_t *json = jq_read_all(fd, &jlen, flt);
    if (!json) return -1;
    FireBytes json_s = { json, (uint64_t)jlen };

#ifdef FIRE_TOOLS_OP_SELECT
    if (allow_fast && eval_mode == 1) {
        uint8_t pref[4608];
        FireMutBytes pref_m = { pref, sizeof(pref) };
        uint64_t plen = fire_check(fire_jq_build_prefix(&filt_s, &steps_c, &pref_m, &st_a), flt);
        if (flt && flt->lib_mode && flt->err_code) {
            free(json);
            return -1;
        }
        size_t fcap = (jlen + 64 > 65536) ? (jlen + 64) : 65536;
        uint8_t *fout = (uint8_t *)xmalloc(fcap);
        FireMutBytes fout_m = { fout, (uint64_t)fcap };
        FireBytes pref_s = { pref, plen };
        FireResult rr = fire_jq_raw_fast(&json_s, &filt_s, &steps_c, &pref_s, &fout_m, &st_a);
        if (rr.ok && rr.value == 1) {
            write_all(1, fout, (size_t)st_words[1], "fjq: write failed");
            free(fout);
            free(json);
            return 0;
        }
        free(fout);
    }
#endif

    size_t node_words = ((jlen / 2) + 66) * 6;
    uint32_t *nodes = (uint32_t *)xmalloc(node_words * sizeof(uint32_t));
    size_t str_cap = jlen + 64;
    uint8_t *strings = (uint8_t *)xmalloc(str_cap);
    FireMutWords nodes_m = { nodes, (uint64_t)node_words };
    FireWords nodes_c = { nodes, (uint64_t)node_words };
    FireMutBytes str_m = { strings, (uint64_t)str_cap };
    FireBytes str_c = { strings, (uint64_t)str_cap };

    FireResult pr = fire_jq_parse(&json_s, &nodes_m, &str_m, &st_a);
    free(json);
    if (!pr.ok || pr.value != 0 || st_words[2] != 0) {
        uint64_t err = st_words[2] ? st_words[2] : 7;
        free(nodes); free(strings);
        return jq_fail(flt, err);
    }

    size_t out_cap = (eval_mode >= 2) ? 64 : ((jlen * 2 + 64 > 65536) ? (jlen * 2 + 64) : 65536);
    uint8_t *out = (uint8_t *)xmalloc(out_cap);
    for (;;) {
        FireMutBytes out_m = { out, (uint64_t)out_cap };
        FireResult er = fire_jq_eval(&filt_s, &steps_c, &nodes_c, &str_c, &out_m, &st_a, eval_mode);
        if (!er.ok) {
            free(out); free(nodes); free(strings);
            if (fire_fail_code(flt, 8)) return -1;
            fprintf(stderr, "fire runtime invariant failed\n");
            exit(2);
        }
        if (er.value == 0) break;
        if (er.value == 1 || st_words[2] != 0) {
            uint64_t err = st_words[2] ? st_words[2] : 7;
            free(out); free(nodes); free(strings);
            return jq_fail(flt, err);
        }
        if (out_cap >= (1ULL << 28)) {
            free(out); free(nodes); free(strings);
            return jq_fail(flt, 16);
        }
        out_cap *= 2;
        out = (uint8_t *)xrealloc(out, out_cap);
        st_words[1] = 0;
    }

    if (eval_mode <= 1) {
        write_all(1, out, (size_t)st_words[1], "fjq: write failed");
    } else if (val_out) {
        *val_out = st_words[5];
    }
    free(out);
    free(nodes);
    free(strings);
    return 0;
}

static int jq_exec_fd(int fd, const uint8_t *filt, size_t flen, uint64_t eval_mode,
                      int allow_fast, FireFault *flt, uint64_t *val_out) {
    uint32_t steps[195];
    uint64_t st_words[12];
    memset(st_words, 0, sizeof(st_words));
    FireAtomicWords st_a = { st_words, 12 };
    FireBytes filt_s = { filt ? filt : (const uint8_t *)"", (uint64_t)flen };
    FireMutWords steps_m = { steps, 195 };

    FireResult fr = fire_jq_filter(&filt_s, &steps_m, &st_a);
    if (!fr.ok || fr.value != 0 || st_words[2] != 0) {
        return jq_fail(flt, st_words[2] ? st_words[2] : (fr.value ? fr.value : 7));
    }
    return jq_exec_fd_parsed(fd, filt, flen, steps, st_words, eval_mode, allow_fast, flt, val_out);
}
#endif

// ============================================================================
// TREE SECTION (Files.fileBytes/countFiles, tools.find/bytes)
// ============================================================================
#if defined(FIRE_TOOLS_OP_FIND) || defined(FIRE_TOOLS_OP_BYTES) || \
    defined(FIRE_TOOLS_OP_SIZE) || defined(FIRE_TOOLS_OP_NAMES)
extern FireResult fire_tree_atomic(FireAtomicWords *shared, uint64_t op, uint64_t arg);
extern FireResult fire_tree_filter(const FireBytes *name, const FireBytes *pat, uint64_t flags);
#ifdef __APPLE__
#if defined(FIRE_TOOLS_OP_BYTES) || defined(FIRE_TOOLS_OP_SIZE)
extern FireResult fire_tree_darwin_du(const FireBytes *buf, const FireWords *wBuf, uint64_t recCount, FireMutWords *subDirs,
                                      FireAtomicWords *st, uint64_t skipHidden);
#endif
#if defined(FIRE_TOOLS_OP_FIND) || defined(FIRE_TOOLS_OP_NAMES)
extern FireResult fire_tree_darwin_fd(const FireBytes *buf, const FireWords *wBuf, const FireBytes *pat,
                                      const FireBytes *pre, FireMutBytes *out, FireMutWords *subDirs,
                                      FireAtomicWords *st, uint64_t flags);
#endif
#else
extern FireResult fire_tree_linux_batch(const FireBytes *buf, const FireBytes *pat, const FireBytes *pre,
                                        FireMutBytes *out, FireMutWords *entries, FireAtomicWords *st,
                                        uint64_t mode, uint64_t flags);
#endif

typedef struct {
    char *name;
    size_t len;
} TreeSubdir;

typedef struct {
    TreeSubdir *items;
    size_t count;
    size_t cap;
#ifdef __APPLE__
    size_t pool_used;
    TreeSubdir inline_items[32];
    char pool[1024];
#endif
} TreeSubList;

static FIRE_MAYBE_UNUSED void tree_sublist_init(TreeSubList *list) {
    list->items = NULL;
    list->count = 0;
    list->cap = 0;
#ifdef __APPLE__
    list->pool_used = 0;
#endif
}

static FIRE_MAYBE_UNUSED void tree_sublist_push(TreeSubList *list, const char *name, size_t len) {
#ifdef __APPLE__
    if (!list->items) {
        list->items = list->inline_items;
        list->cap = 32;
    }
    if (list->count == list->cap) {
        size_t next = list->cap * 2;
        if (list->items == list->inline_items) {
            TreeSubdir *ni = (TreeSubdir *)xmalloc(next * sizeof(TreeSubdir));
            memcpy(ni, list->inline_items, list->count * sizeof(TreeSubdir));
            list->items = ni;
        } else {
            list->items = (TreeSubdir *)xrealloc(list->items, next * sizeof(TreeSubdir));
        }
        list->cap = next;
    }
    char *copy;
    if (len + 1 <= sizeof(list->pool) - list->pool_used) {
        copy = list->pool + list->pool_used;
        list->pool_used += len + 1;
    } else {
        copy = (char *)xmalloc(len + 1);
    }
#else
    if (list->count == list->cap) {
        size_t next = list->cap ? list->cap * 2 : 32;
        list->items = (TreeSubdir *)xrealloc(list->items, next * sizeof(TreeSubdir));
        list->cap = next;
    }
    char *copy = (char *)xmalloc(len + 1);
#endif
    memcpy(copy, name, len);
    copy[len] = '\0';
    list->items[list->count].name = copy;
    list->items[list->count].len = len;
    list->count++;
}

static FIRE_MAYBE_UNUSED void tree_sublist_free(TreeSubList *list) {
#ifdef __APPLE__
    uintptr_t p_lo = (uintptr_t)list->pool;
    uintptr_t p_hi = (uintptr_t)(list->pool + sizeof(list->pool));
    for (size_t i = 0; i < list->count; i++) {
        uintptr_t p = (uintptr_t)list->items[i].name;
        if (p < p_lo || p >= p_hi) free(list->items[i].name);
    }
    if (list->items && list->items != list->inline_items) free(list->items);
#else
    for (size_t i = 0; i < list->count; i++) free(list->items[i].name);
    free(list->items);
#endif
}

static char *tree_join_prefix(const char *pre, size_t pre_len, const char *name, size_t name_len, int add_slash, size_t *out_len) {
    size_t need = pre_len + name_len + (add_slash ? 1 : 0);
    char *s = (char *)xmalloc(need + 1);
    if (pre_len) memcpy(s, pre, pre_len);
    if (name_len) memcpy(s + pre_len, name, name_len);
    if (add_slash) s[pre_len + name_len] = '/';
    s[need] = '\0';
    *out_len = need;
    return s;
}

typedef struct {
    int is_du;          // 1 = fdu/size/bytes, 0 = ffd/find/names
    int count_only;     // 1 = Files.countFiles
    int skip_hidden;    // 1 = skip '.' entries (tools/Files.*)
    int tty;            // 1 = sanitize stdout bytes
    const char *prog;
    const uint8_t *pat;
    size_t pat_len;
    FireFault *flt;     // non-NULL only in lib_mode (serial or protected err latch)
    fire_mutex_t out_mtx;
    int have_mtx;
    uint64_t shared[4]; // [0]=next job idx, [1]=first fault (tree.fire), [2..3]=reserved
} TreeCfg;

// Job 0 is the root directory, job i + 1 its subdirectory i. A fault is 16 * job + code (5/6/8).
static uint64_t tree_first_fault(FireAtomicWords *sh) {
    FireResult r = fire_tree_atomic(sh, 2, 0);
    return r.ok ? r.value : 8;
}

// Only a fault in this job or an earlier one may stop it: a later one is not the first.
static int tree_stopped(FireAtomicWords *sh, uint64_t job) {
    uint64_t fault = tree_first_fault(sh);
    return fault != 0 && fault / 16 <= job;
}

static void tree_report_err(TreeCfg *cfg, const char *label, const char *msg, uint64_t lib_code, uint64_t job) {
    FireAtomicWords sh = { cfg->shared, 4 };
    uint64_t fault = job * 16 + (lib_code ? lib_code : 8);
    if (cfg->flt && cfg->flt->lib_mode) {
        fire_tree_atomic(&sh, 1, fault);
        return;
    }
    if (cfg->have_mtx) fire_mutex_lock(&cfg->out_mtx);
    write_all(2, cfg->prog, strlen(cfg->prog), NULL);
    write_all(2, ": ", 2, NULL);
    write_clean_bytes(2, (const uint8_t *)label, strlen(label), 1);
    write_all(2, ": ", 2, NULL);
    write_all(2, msg, strlen(msg), NULL);
    write_all(2, "\n", 1, NULL);
    if (cfg->have_mtx) fire_mutex_unlock(&cfg->out_mtx);
    fire_tree_atomic(&sh, 1, fault);
}

static void tree_flush_out(TreeCfg *cfg, uint8_t *out_buf, size_t *out_used) {
    if (*out_used == 0) return;
    if (cfg->have_mtx) fire_mutex_lock(&cfg->out_mtx);
    write_all(1, out_buf, *out_used, cfg->prog);
    if (cfg->have_mtx) fire_mutex_unlock(&cfg->out_mtx);
    *out_used = 0;
}

static void tree_emit_direct(TreeCfg *cfg, const char *pre, size_t pre_len, const uint8_t *name, size_t name_len) {
    if (cfg->have_mtx) fire_mutex_lock(&cfg->out_mtx);
    if (cfg->tty) {
        if (pre_len) write_clean_bytes(1, (const uint8_t *)pre, pre_len, 1);
        if (name_len) write_clean_bytes(1, name, name_len, 1);
        write_all(1, "\n", 1, cfg->prog);
    } else {
        if (pre_len) write_all(1, pre, pre_len, cfg->prog);
        if (name_len) write_all(1, name, name_len, cfg->prog);
        write_all(1, "\n", 1, cfg->prog);
    }
    if (cfg->have_mtx) fire_mutex_unlock(&cfg->out_mtx);
}

static int tree_name_matches(const char *name, size_t nlen, const uint8_t *pat, size_t plen) {
    if (plen == 0) return 1;
    FireBytes nb = { (const uint8_t *)name, (uint64_t)nlen };
    FireBytes pb = { pat, (uint64_t)plen };
    FireResult r = fire_tree_filter(&nb, &pb, 8); /* bit 8 = matchPatSubstr in tree.fire */
    return r.ok && r.value != 0;
}

#define TREE_BULK_CAP 65536
#define TREE_ENT_CAP 3072
typedef struct {
    uint8_t *bulk_buf;
    uint32_t *ent_buf;
} TreeScratch;

static void tree_walk_fd(TreeCfg *cfg, TreeScratch *sc, int dir_fd, int close_dir_fd, const char *dir_label,
                         const char *pre, size_t pre_len, uint64_t depth, uint64_t *acc,
                         uint8_t *out_buf, size_t out_cap, size_t *out_used,
                         TreeSubList *root_subs, uint64_t job);

static void tree_descend_child(TreeCfg *cfg, TreeScratch *sc, int parent_fd, const char *name, size_t nlen,
                               const char *pre, size_t pre_len, uint64_t depth, uint64_t *acc,
                               uint8_t *out_buf, size_t out_cap, size_t *out_used,
                               TreeSubList *root_subs, uint64_t job);

#ifdef __APPLE__
static void tree_readdir_fallback(TreeCfg *cfg, TreeScratch *sc, int dir_fd, int close_dir_fd, const char *dir_label,
                                  const char *pre, size_t pre_len, uint64_t depth, uint64_t *acc,
                                  uint8_t *out_buf, size_t out_cap, size_t *out_used,
                                  TreeSubList *root_subs, uint64_t job) {
    int fd_for_dir = close_dir_fd ? dir_fd : dup(dir_fd);
    if (fd_for_dir < 0) {
        int e = errno;
        if (close_dir_fd) close(dir_fd);
        tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
        return;
    }
    DIR *d = fdopendir(fd_for_dir);
    if (!d) {
        int e = errno;
        close(fd_for_dir);
        tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
        return;
    }
    FireAtomicWords sh = { cfg->shared, 4 };
    for (;;) {
        if (tree_stopped(&sh, job)) break;
        errno = 0;
        struct dirent *de = readdir(d);
        if (!de) {
            if (errno != 0) {
                int e = errno;
                tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
            }
            break;
        }
        const char *name = de->d_name;
        if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) continue;
        if (cfg->skip_hidden && name[0] == '.') continue;
        size_t nlen = strlen(name);
        if (!cfg->is_du) {
#ifdef DT_REG
            if (de->d_type == DT_REG) {
                if (tree_name_matches(name, nlen, cfg->pat, cfg->pat_len)) {
                    if (cfg->count_only) {
                        (*acc)++;
                    } else if (!cfg->tty && out_buf && pre_len + nlen + 1 <= out_cap) {
                        size_t need = pre_len + nlen + 1;
                        if (*out_used + need > out_cap) tree_flush_out(cfg, out_buf, out_used);
                        if (pre_len) memcpy(out_buf + *out_used, pre, pre_len);
                        if (nlen) memcpy(out_buf + *out_used + pre_len, name, nlen);
                        out_buf[*out_used + need - 1] = '\n';
                        *out_used += need;
                    } else {
                        tree_flush_out(cfg, out_buf, out_used);
                        tree_emit_direct(cfg, pre, pre_len, (const uint8_t *)name, nlen);
                    }
                }
                continue;
            }
#endif
        }
        struct stat st;
        if (fstatat(dir_fd, name, &st, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno != ENOENT) {
                int e = errno;
                tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
                break;
            }
            continue;
        }
        if (S_ISDIR(st.st_mode)) {
            if (root_subs && depth == 0) {
                tree_sublist_push(root_subs, name, nlen);
            } else {
                tree_descend_child(cfg, sc, dir_fd, name, nlen, pre, pre_len, depth, acc,
                                   out_buf, out_cap, out_used, NULL, job);
            }
        } else if (S_ISREG(st.st_mode)) {
            if (cfg->is_du) {
                if (st.st_size < 0) {
                    size_t fl = 0; char *fp = tree_join_prefix(pre, pre_len, name, nlen, 0, &fl);
                    tree_report_err(cfg, fp, "negative file size", 8, job);
                    free(fp); break;
                }
                uint64_t sz = (uint64_t)st.st_size;
                if (sz > UINT64_MAX - *acc) {
                    size_t fl = 0; char *fp = tree_join_prefix(pre, pre_len, name, nlen, 0, &fl);
                    tree_report_err(cfg, fp, "byte count overflow", 8, job);
                    free(fp); break;
                }
                *acc += sz;
            } else if (tree_name_matches(name, nlen, cfg->pat, cfg->pat_len)) {
                if (cfg->count_only) {
                    (*acc)++;
                } else if (!cfg->tty && out_buf && pre_len + nlen + 1 <= out_cap) {
                    size_t need = pre_len + nlen + 1;
                    if (*out_used + need > out_cap) tree_flush_out(cfg, out_buf, out_used);
                    if (pre_len) memcpy(out_buf + *out_used, pre, pre_len);
                    if (nlen) memcpy(out_buf + *out_used + pre_len, name, nlen);
                    out_buf[*out_used + need - 1] = '\n';
                    *out_used += need;
                } else {
                    tree_flush_out(cfg, out_buf, out_used);
                    tree_emit_direct(cfg, pre, pre_len, (const uint8_t *)name, nlen);
                }
            }
        }
    }
    if (closedir(d) != 0) {
        int e = errno;
        tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
    }
}
#endif

static void tree_match_and_emit(TreeCfg *cfg, const char *name, size_t nlen, const char *pre, size_t pre_len,
                                uint64_t *acc, uint8_t *out_buf, size_t out_cap, size_t *out_used) {
    if (!tree_name_matches(name, nlen, cfg->pat, cfg->pat_len)) return;
    if (cfg->count_only) {
        (*acc)++;
    } else if (!cfg->tty && out_buf && pre_len + nlen + 1 <= out_cap) {
        size_t need = pre_len + nlen + 1;
        if (*out_used + need > out_cap) tree_flush_out(cfg, out_buf, out_used);
        if (pre_len) memcpy(out_buf + *out_used, pre, pre_len);
        if (nlen) memcpy(out_buf + *out_used + pre_len, name, nlen);
        out_buf[*out_used + need - 1] = '\n';
        *out_used += need;
    } else {
        tree_flush_out(cfg, out_buf, out_used);
        tree_emit_direct(cfg, pre, pre_len, (const uint8_t *)name, nlen);
    }
}

static void tree_descend_child(TreeCfg *cfg, TreeScratch *sc, int parent_fd, const char *name, size_t nlen,
                               const char *pre, size_t pre_len, uint64_t depth, uint64_t *acc,
                               uint8_t *out_buf, size_t out_cap, size_t *out_used,
                               TreeSubList *root_subs, uint64_t job) {
    if (root_subs && depth == 0) {
        tree_sublist_push(root_subs, name, nlen);
        return;
    }
    char lbl_stk[256];
    char sp_stk[256];
    size_t sl = pre_len + nlen;
    size_t sp_len = sl + 1;
    int heap_paths = (sl + 2 > sizeof(sp_stk));
    char *lbl = heap_paths ? tree_join_prefix(pre, pre_len, name, nlen, 0, &sl) : lbl_stk;
    if (!heap_paths) {
        if (pre_len) memcpy(lbl_stk, pre, pre_len);
        if (nlen) memcpy(lbl_stk + pre_len, name, nlen);
        lbl_stk[sl] = '\0';
    }
    if (depth + 1 > 64) {
        tree_report_err(cfg, lbl, "directory depth exceeds 64", 8, job);
        if (heap_paths) free(lbl);
        return;
    }
    int cfd = openat(parent_fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    if (cfd < 0) {
        int e = errno;
        tree_report_err(cfg, lbl, strerror(e), fire_errno_code(e), job);
        if (heap_paths) free(lbl);
        return;
    }
    char *sp = heap_paths ? tree_join_prefix(pre, pre_len, name, nlen, 1, &sp_len) : sp_stk;
    if (!heap_paths) {
        if (sl) memcpy(sp_stk, lbl_stk, sl);
        sp_stk[sl] = '/';
        sp_stk[sl + 1] = '\0';
    }
    tree_walk_fd(cfg, sc, cfd, 1, lbl, sp, sp_len, depth + 1, acc,
                 out_buf, out_cap, out_used, NULL, job);
    if (heap_paths) {
        free(sp);
        free(lbl);
    }
}

static void tree_handle_fallback_entry(TreeCfg *cfg, int dir_fd, const char *dir_label, const char *name, size_t nlen,
                                       const char *pre, size_t pre_len, uint64_t depth, uint64_t *acc,
                                       uint8_t *out_buf, size_t out_cap, size_t *out_used,
                                       TreeSubList *local_subs, TreeSubList *root_subs, uint64_t job) {
    struct stat st;
    if (fstatat(dir_fd, name, &st, AT_SYMLINK_NOFOLLOW) != 0) {
        if (errno != ENOENT) {
            int e = errno;
            tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
        }
        return;
    }
    if (S_ISDIR(st.st_mode)) {
        if (root_subs && depth == 0) tree_sublist_push(root_subs, name, nlen);
        else tree_sublist_push(local_subs, name, nlen);
    } else if (S_ISREG(st.st_mode)) {
        if (cfg->is_du) {
            if (st.st_size < 0) {
                size_t fl = 0; char *fp = tree_join_prefix(pre, pre_len, name, nlen, 0, &fl);
                tree_report_err(cfg, fp, "negative file size", 8, job);
                free(fp);
                return;
            }
            uint64_t sz = (uint64_t)st.st_size;
            if (sz > UINT64_MAX - *acc) {
                size_t fl = 0; char *fp = tree_join_prefix(pre, pre_len, name, nlen, 0, &fl);
                tree_report_err(cfg, fp, "byte count overflow", 8, job);
                free(fp);
                return;
            }
            *acc += sz;
        } else {
            tree_match_and_emit(cfg, name, nlen, pre, pre_len, acc, out_buf, out_cap, out_used);
        }
    }
}

#ifdef __APPLE__
#if defined(FIRE_TOOLS_OP_FIND) || defined(FIRE_TOOLS_OP_NAMES)
extern ssize_t __getdirentries64(int fd, void *buf, size_t nbytes, off_t *basep);
_Static_assert(offsetof(struct dirent, d_ino) == 0 && sizeof(((struct dirent *)0)->d_ino) == 8, "dirent.d_ino");
_Static_assert(offsetof(struct dirent, d_reclen) == 16 && sizeof(((struct dirent *)0)->d_reclen) == 2, "dirent.d_reclen");
_Static_assert(offsetof(struct dirent, d_namlen) == 18 && sizeof(((struct dirent *)0)->d_namlen) == 2, "dirent.d_namlen");
_Static_assert(offsetof(struct dirent, d_type) == 20 && sizeof(((struct dirent *)0)->d_type) == 1, "dirent.d_type");
_Static_assert(offsetof(struct dirent, d_name) == 21, "dirent.d_name");
_Static_assert(DT_UNKNOWN == 0 && DT_DIR == 4 && DT_REG == 8, "dirent DT_*");
#endif
#endif

static void tree_walk_fd(TreeCfg *cfg, TreeScratch *sc, int dir_fd, int close_dir_fd, const char *dir_label,
                         const char *pre, size_t pre_len, uint64_t depth, uint64_t *acc,
                         uint8_t *out_buf, size_t out_cap, size_t *out_used,
                         TreeSubList *root_subs, uint64_t job) {
    FireAtomicWords sh = { cfg->shared, 4 };
    if (tree_stopped(&sh, job)) {
        if (close_dir_fd) close(dir_fd);
        return;
    }
    if (depth > 64) {
        if (close_dir_fd) close(dir_fd);
        tree_report_err(cfg, dir_label, "directory depth exceeds 64", 8, job);
        return;
    }

    uint8_t *bulk_buf = sc->bulk_buf;
    uint32_t *ent_buf = sc->ent_buf;
    TreeSubList local_subs;
    tree_sublist_init(&local_subs);
    uint64_t st_words[10];
    memset(st_words, 0, sizeof(st_words));
    FireAtomicWords st_a = { st_words, 10 };
    FireMutWords ent_m = { ent_buf, TREE_ENT_CAP * 3 };

#ifdef __APPLE__
    if (cfg->is_du) {
#if defined(FIRE_TOOLS_OP_BYTES) || defined(FIRE_TOOLS_OP_SIZE)
#ifndef FSOPT_PACK_INVAL_ATTRS
#define FSOPT_PACK_INVAL_ATTRS 0x00000008
#endif
        struct attrlist al;
        memset(&al, 0, sizeof(al));
        al.bitmapcount = ATTR_BIT_MAP_COUNT;
        al.commonattr = ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_ERROR | ATTR_CMN_OBJTYPE | ATTR_CMN_NAME;
        al.fileattr = ATTR_FILE_DATALENGTH;

        int first_batch = 1;
        for (;;) {
            if (tree_stopped(&sh, job)) break;
            int cnt = getattrlistbulk(dir_fd, &al, bulk_buf, TREE_BULK_CAP, FSOPT_PACK_INVAL_ATTRS);
            if (cnt < 0) {
                int e = errno;
                if (e == EINTR) continue;
                if (first_batch && (e == ENOTSUP || e == EOPNOTSUPP || e == EINVAL || e == EFTYPE)) {
                    tree_readdir_fallback(cfg, sc, dir_fd, close_dir_fd, dir_label, pre, pre_len,
                                          depth, acc, out_buf, out_cap, out_used, root_subs, job);
                    return;
                }
                tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
                break;
            }
            first_batch = 0;
            if (cnt == 0) break;
            if ((size_t)cnt > TREE_ENT_CAP) {
                tree_report_err(cfg, dir_label, "bulk record count overflow", 8, job);
                break;
            }
            FireBytes b = { bulk_buf, TREE_BULK_CAP };
            FireWords w = { (const uint32_t *)bulk_buf, TREE_BULK_CAP / 4 };
            FireResult dr = fire_tree_darwin_du(&b, &w, (uint64_t)cnt, &ent_m, &st_a, (uint64_t)cfg->skip_hidden);
            if (!dr.ok || dr.value != 0 || st_words[2] != 0) {
                uint64_t e = st_words[2];
                const char *msg = (e == 4) ? "negative file size"
                                : (e == 5) ? "byte count overflow"
                                : "bulk read error";
                const char *lbl = (e == 4 || e == 5) ? (const char *)(bulk_buf + st_words[8]) : dir_label;
                tree_report_err(cfg, lbl, msg, 8, job);
                break;
            }
            uint64_t nent = st_words[4];
            for (uint64_t k = 0; k < nent; k++) {
                uint32_t noff = ent_buf[k * 3];
                uint32_t nlen = ent_buf[k * 3 + 1];
                uint32_t kind = ent_buf[k * 3 + 2];
                const char *nm = (const char *)(bulk_buf + noff);
                if (kind == 1) {
                    if (root_subs && depth == 0) tree_sublist_push(root_subs, nm, nlen);
                    else tree_sublist_push(&local_subs, nm, nlen);
                } else {
                    tree_handle_fallback_entry(cfg, dir_fd, dir_label, nm, nlen, pre, pre_len,
                                               depth, &st_words[3], out_buf, out_cap, out_used,
                                               &local_subs, root_subs, job);
                    if (tree_stopped(&sh, job)) break;
                }
            }
        }
#endif
    } else {
#if defined(FIRE_TOOLS_OP_FIND) || defined(FIRE_TOOLS_OP_NAMES)
        off_t basep = 0;
        int first_batch = 1;
        for (;;) {
            if (tree_stopped(&sh, job)) break;
            ssize_t got = __getdirentries64(dir_fd, bulk_buf, TREE_BULK_CAP, &basep);
            if (got < 0) {
                int e = errno;
                if (e == EINTR) continue;
                if (first_batch && (e == ENOTSUP || e == EOPNOTSUPP || e == EINVAL || e == EFTYPE)) {
                    tree_readdir_fallback(cfg, sc, dir_fd, close_dir_fd, dir_label, pre, pre_len,
                                          depth, acc, out_buf, out_cap, out_used, root_subs, job);
                    return;
                }
                tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
                break;
            }
            first_batch = 0;
            if (got == 0) break;
            if ((size_t)got > TREE_BULK_CAP) {
                tree_report_err(cfg, dir_label, "bulk record count overflow", 8, job);
                break;
            }
            FireBytes b = { bulk_buf, (uint64_t)got };
            FireWords w = { (const uint32_t *)bulk_buf, (uint64_t)got / 4 };
            FireBytes pat_s = { cfg->pat ? cfg->pat : (const uint8_t *)"", (uint64_t)cfg->pat_len };
            FireBytes pre_s = { (const uint8_t *)pre, (uint64_t)pre_len };
            uint64_t flags = (uint64_t)(cfg->skip_hidden ? 1 : 0) | (uint64_t)(cfg->count_only ? 2 : 0);
            st_words[0] = 0;
            st_words[4] = 0;
            st_words[5] = 0;
            st_words[9] = 0;
            st_words[1] = (uint64_t)*out_used;
            for (;;) {
                FireMutBytes out_m = { out_buf, (uint64_t)out_cap };
                FireResult fr = fire_tree_darwin_fd(&b, &w, &pat_s, &pre_s, &out_m, &ent_m, &st_a, flags);
                *out_used = (size_t)st_words[1];
                if (!fr.ok || fr.value == 3 || st_words[2] != 0) {
                    tree_report_err(cfg, dir_label, "bulk read error", 8, job);
                    break;
                }
                if (fr.value == 0) break;
                if (fr.value == 1) {
                    tree_flush_out(cfg, out_buf, out_used);
                    st_words[1] = 0;
                } else if (fr.value == 2) {
                    tree_flush_out(cfg, out_buf, out_used);
                    st_words[1] = 0;
                    const uint8_t *nm = bulk_buf + st_words[6];
                    size_t nl = (size_t)st_words[7];
                    tree_emit_direct(cfg, pre, pre_len, nm, nl);
                }
            }
            if (tree_stopped(&sh, job)) break;
            uint64_t nent = st_words[4];
            for (uint64_t k = 0; k < nent; k++) {
                uint32_t noff = ent_buf[k * 3];
                uint32_t nlen = ent_buf[k * 3 + 1];
                uint32_t kind = ent_buf[k * 3 + 2];
                const char *nm = (const char *)(bulk_buf + noff);
                if (kind == 1) {
                    if (root_subs && depth == 0) tree_sublist_push(root_subs, nm, nlen);
                    else tree_sublist_push(&local_subs, nm, nlen);
                } else {
                    tree_handle_fallback_entry(cfg, dir_fd, dir_label, nm, nlen, pre, pre_len,
                                               depth, &st_words[3], out_buf, out_cap, out_used,
                                               &local_subs, root_subs, job);
                    if (tree_stopped(&sh, job)) break;
                }
            }
        }
#endif
    }
#else
    for (;;) {
        if (tree_stopped(&sh, job)) break;
        long n = syscall(SYS_getdents64, dir_fd, bulk_buf, TREE_BULK_CAP);
        if (n < 0) {
            int e = errno;
            tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
            break;
        }
        if (n == 0) break;
        FireBytes b = { bulk_buf, (uint64_t)n };
        FireBytes pat_s = { cfg->pat ? cfg->pat : (const uint8_t *)"", (uint64_t)cfg->pat_len };
        FireBytes pre_s = { (const uint8_t *)pre, (uint64_t)pre_len };
        uint64_t mode = cfg->is_du ? 0 : (cfg->count_only ? 2 : 1);
        uint64_t flags = (uint64_t)(cfg->skip_hidden ? 1 : 0);
        st_words[0] = 0;
        st_words[4] = 0;
        st_words[1] = (uint64_t)*out_used;
        for (;;) {
            FireMutBytes out_m = { out_buf, (uint64_t)out_cap };
            FireResult lr = fire_tree_linux_batch(&b, &pat_s, &pre_s, &out_m, &ent_m, &st_a, mode, flags);
            *out_used = (size_t)st_words[1];
            if (!lr.ok || lr.value == 3 || st_words[2] != 0) {
                tree_report_err(cfg, dir_label, "getdents error", 8, job);
                break;
            }
            if (lr.value == 0) break;
            if (lr.value == 1) {
                tree_flush_out(cfg, out_buf, out_used);
                st_words[1] = 0;
            } else if (lr.value == 2) {
                tree_flush_out(cfg, out_buf, out_used);
                st_words[1] = 0;
                const uint8_t *nm = bulk_buf + st_words[6];
                size_t nl = (size_t)st_words[7];
                tree_emit_direct(cfg, pre, pre_len, nm, nl);
            }
        }
        if (tree_stopped(&sh, job)) break;
        uint64_t nent = st_words[4];
        for (uint64_t k = 0; k < nent; k++) {
            uint32_t noff = ent_buf[k * 3];
            uint32_t nlen = ent_buf[k * 3 + 1];
            uint32_t dtype = ent_buf[k * 3 + 2];
            const char *nm = (const char *)(bulk_buf + noff);
            if (dtype == 4) {
                if (root_subs && depth == 0) tree_sublist_push(root_subs, nm, nlen);
                else tree_sublist_push(&local_subs, nm, nlen);
            } else {
                tree_handle_fallback_entry(cfg, dir_fd, dir_label, nm, nlen, pre, pre_len,
                                           depth, &st_words[3], out_buf, out_cap, out_used,
                                           &local_subs, root_subs, job);
                if (tree_stopped(&sh, job)) break;
            }
        }
    }
#endif

    if (st_words[3] > UINT64_MAX - *acc) {
        tree_report_err(cfg, dir_label, "byte count overflow", 8, job);
    } else {
        *acc += st_words[3];
    }

    for (size_t i = 0; i < local_subs.count; i++) {
        if (tree_stopped(&sh, job)) break;
        tree_descend_child(cfg, sc, dir_fd, local_subs.items[i].name, local_subs.items[i].len,
                           pre, pre_len, depth, acc, out_buf, out_cap, out_used, NULL, job);
    }
    tree_sublist_free(&local_subs);

    if (close_dir_fd) {
        if (close(dir_fd) != 0) {
            int e = errno;
            tree_report_err(cfg, dir_label, strerror(e), fire_errno_code(e), job);
        }
    }
}

typedef struct {
    TreeCfg *cfg;
    int root_fd;
    const char *root_pre;
    size_t root_pre_len;
    TreeSubList *subs;
    uint64_t accs[12];
} TreeParCtx;

static void tree_par_worker(void *raw, size_t idx) {
    TreeParCtx *pc = (TreeParCtx *)raw;
    TreeCfg *cfg = pc->cfg;
    FireAtomicWords sh = { cfg->shared, 4 };
    TreeScratch sc;
    size_t out_cap = (!cfg->is_du && !cfg->count_only && !cfg->tty) ? 65536 : 0;
#ifdef __APPLE__
    uint8_t s_bulk[TREE_BULK_CAP];
    uint32_t s_ent[TREE_ENT_CAP * 3];
    sc.bulk_buf = s_bulk;
    sc.ent_buf = s_ent;
#if defined(FIRE_TOOLS_OP_FIND) || defined(FIRE_TOOLS_OP_NAMES)
    uint8_t s_out[65536];
    uint8_t *out_buf = out_cap ? s_out : NULL;
#else
    uint8_t *out_buf = out_cap ? (uint8_t *)xmalloc(out_cap) : NULL;
#endif
#else
    sc.bulk_buf = (uint8_t *)xmalloc(TREE_BULK_CAP);
    sc.ent_buf = (uint32_t *)xmalloc(TREE_ENT_CAP * 3 * sizeof(uint32_t));
    uint8_t *out_buf = out_cap ? (uint8_t *)xmalloc(out_cap) : NULL;
#endif
    size_t out_used = 0;
    uint64_t local_acc = 0;

    for (;;) {
        FireResult cr = fire_tree_atomic(&sh, 0, 0);
        uint64_t sub = cr.ok ? cr.value : UINT64_MAX;
        if (sub >= (uint64_t)pc->subs->count || tree_stopped(&sh, sub + 1)) break;
        TreeSubdir *sd = &pc->subs->items[(size_t)sub];
        tree_descend_child(cfg, &sc, pc->root_fd, sd->name, sd->len, pc->root_pre, pc->root_pre_len,
                           0, &local_acc, out_buf, out_cap, &out_used, NULL, sub + 1);
    }

    if (out_used > 0) tree_flush_out(cfg, out_buf, &out_used);
#ifdef __APPLE__
#if !defined(FIRE_TOOLS_OP_FIND) && !defined(FIRE_TOOLS_OP_NAMES)
    free(out_buf);
#endif
#else
    free(out_buf);
    free(sc.ent_buf);
    free(sc.bulk_buf);
#endif
    pc->accs[idx] = local_acc;
}

static int tree_walk_root_fd(int root_fd, const char *root_label, const char *pre, size_t pre_len,
                             int is_du, int count_only, int skip_hidden, int allow_parallel,
                             const char *prog, const uint8_t *pat, size_t pat_len,
                             FireFault *flt, uint64_t *total_out) {
    TreeCfg cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.is_du = is_du;
    cfg.count_only = count_only;
    cfg.skip_hidden = skip_hidden;
    cfg.tty = (!is_du && !count_only) ? isatty(1) : 0;
    cfg.prog = prog;
    cfg.pat = pat;
    cfg.pat_len = pat_len;
    cfg.flt = flt;
    fire_mutex_init(&cfg.out_mtx);
    cfg.have_mtx = 1;

    TreeSubList root_subs;
    tree_sublist_init(&root_subs);
    TreeScratch root_sc;
    size_t out_cap = (!is_du && !count_only && !cfg.tty) ? 65536 : 0;
#ifdef __APPLE__
    uint8_t r_bulk[TREE_BULK_CAP];
    uint32_t r_ent[TREE_ENT_CAP * 3];
    root_sc.bulk_buf = r_bulk;
    root_sc.ent_buf = r_ent;
#if defined(FIRE_TOOLS_OP_FIND) || defined(FIRE_TOOLS_OP_NAMES)
    uint8_t r_out[65536];
    uint8_t *out_buf = out_cap ? r_out : NULL;
#else
    uint8_t *out_buf = out_cap ? (uint8_t *)xmalloc(out_cap) : NULL;
#endif
#else
    root_sc.bulk_buf = (uint8_t *)xmalloc(TREE_BULK_CAP);
    root_sc.ent_buf = (uint32_t *)xmalloc(TREE_ENT_CAP * 3 * sizeof(uint32_t));
    uint8_t *out_buf = out_cap ? (uint8_t *)xmalloc(out_cap) : NULL;
#endif
    size_t out_used = 0;
    uint64_t total = 0;

    tree_walk_fd(&cfg, &root_sc, root_fd, 0, root_label, pre, pre_len, 0, &total,
                 out_buf, out_cap, &out_used, &root_subs, 0);

    FireAtomicWords sh = { cfg.shared, 4 };
    if (tree_first_fault(&sh) == 0 && root_subs.count > 0) {
        size_t nworkers = 1;
#ifdef __APPLE__
        size_t par_min = 4;
#else
        size_t par_min = 2;
#endif
        if (allow_parallel && root_subs.count >= par_min) {
            struct rlimit rl;
            if (!flt || (getrlimit(RLIMIT_NOFILE, &rl) == 0 && rl.rlim_cur >= PARALLEL_OPEN_LIMIT)) {
#ifdef __APPLE__
                uint64_t nw = cfg.is_du ? nproc_bounded(4) : nproc_bounded(6);
#else
                uint64_t nw = nproc_bounded(flt && flt->lib_mode ? 8 : 12);
#endif
                nworkers = (nw > 1) ? (size_t)nw : 1;
                if (nworkers > root_subs.count) nworkers = root_subs.count;
            }
        }
        if (nworkers <= 1) {
            for (size_t i = 0; i < root_subs.count; i++) {
                if (tree_first_fault(&sh) != 0) break;
                tree_descend_child(&cfg, &root_sc, root_fd, root_subs.items[i].name, root_subs.items[i].len,
                                   pre, pre_len, 0, &total, out_buf, out_cap, &out_used, NULL, i + 1);
            }
        } else {
            if (out_used > 0) tree_flush_out(&cfg, out_buf, &out_used);
#ifdef __APPLE__
#if !defined(FIRE_TOOLS_OP_FIND) && !defined(FIRE_TOOLS_OP_NAMES)
            free(out_buf);
#endif
            out_buf = NULL;
            root_sc.ent_buf = NULL;
            root_sc.bulk_buf = NULL;
#else
            free(out_buf);
            out_buf = NULL;
            free(root_sc.ent_buf);
            free(root_sc.bulk_buf);
            root_sc.ent_buf = NULL;
            root_sc.bulk_buf = NULL;
#endif
            TreeParCtx pc;
            memset(&pc, 0, sizeof(pc));
            pc.cfg = &cfg;
            pc.root_fd = root_fd;
            pc.root_pre = pre;
            pc.root_pre_len = pre_len;
            pc.subs = &root_subs;
            fire_parallel_run(nworkers, &pc, tree_par_worker);
            for (size_t i = 0; i < nworkers; i++) {
                if (pc.accs[i] > UINT64_MAX - total) {
                    tree_report_err(&cfg, root_label, "byte count overflow", 8, root_subs.count + 1);
                    break;
                }
                total += pc.accs[i];
            }
        }
    }
    if (out_used > 0) tree_flush_out(&cfg, out_buf, &out_used);
#ifdef __APPLE__
#if !defined(FIRE_TOOLS_OP_FIND) && !defined(FIRE_TOOLS_OP_NAMES)
    free(out_buf);
#endif
#else
    free(out_buf);
    free(root_sc.ent_buf);
    free(root_sc.bulk_buf);
#endif

    tree_sublist_free(&root_subs);
    fire_mutex_destroy(&cfg.out_mtx);

    uint64_t err_code = tree_first_fault(&sh) % 16;
    if (err_code != 0) {
        if (fire_fail_code(flt, err_code)) return -1;
        exit(2);
    }
    if (total_out) *total_out = total;
    return 0;
}

#endif // TREE SECTION

// ============================================================================
// FIRE_TOOLS_RUNTIME EXPORTS (#eval tools.* and Files.*)
// ============================================================================
#ifdef FIRE_TOOLS_RUNTIME

#ifdef FIRE_TOOLS_OP_COUNT
uint64_t fire_tools_count(const char *path, const char *pattern) {
    int fd = tools_open_checked(path, 0);
    size_t plen = strlen(pattern);
    if (memchr(pattern, '\n', plen) != NULL) {
        close(fd);
        fprintf(stderr, "tools: newline in literal\n");
        exit(2);
    }
    uint64_t hits = 0;
    FireFault flt = { 0, 0 };
    if (grep_stream_count(fd, (const uint8_t *)pattern, plen, &hits, &flt) != 0) {
        close(fd);
        fprintf(stderr, "tools: count failed\n");
        exit(2);
    }
    if (close(fd) != 0) { fprintf(stderr, "tools: count failed\n"); exit(2); }
    write_u64_nl(1, hits);
    return 0;
}
#endif

#ifdef FIRE_TOOLS_OP_SUM
uint64_t fire_tools_sum(const char *path, uint64_t column, uint64_t sep) {
    int fd = tools_open_checked(path, 0);
    if (column == 0 || (sep != 0 && sep != 44)) {
        close(fd);
        fprintf(stderr, "tools: invalid field separator\n");
        exit(2);
    }
    uint64_t total = 0;
    FireFault flt = { 0, 0 };
    if (awk_pread_sum(fd, sep, column, &total, &flt) != 0 && flt.err_code == 0)
        awk_stream_exec(fd, sep, column, &flt, &total);
    if (close(fd) != 0) { fprintf(stderr, "tools: error closing input\n"); exit(2); }
    write_u64_nl(1, total);
    return 0;
}
#endif

#ifdef FIRE_TOOLS_OP_FIND
uint64_t fire_tools_find(const char *path, const char *pattern) {
    int fd = tools_open_checked(path, 1);
    size_t dlen = strlen(path);
    size_t plen = 0;
    char *pre = tree_join_prefix(path, dlen, "", 0, (dlen > 0 && path[dlen - 1] != '/'), &plen);
    size_t pat_len = strlen(pattern);
    tree_walk_root_fd(fd, path, pre, plen, 0, 0, 1, 1, "tools",
                      (const uint8_t *)pattern, pat_len, NULL, NULL);
    free(pre);
    if (close(fd) != 0) { fprintf(stderr, "tools: find failed\n"); exit(2); }
    return 0;
}
#endif

#ifdef FIRE_TOOLS_OP_BYTES
uint64_t fire_tools_bytes(const char *path, uint64_t unused) {
    (void)unused;
    int fd = tools_open_checked(path, 1);
    size_t dlen = strlen(path);
    size_t plen = 0;
    char *pre = tree_join_prefix(path, dlen, "", 0, (dlen > 0 && path[dlen - 1] != '/'), &plen);
    uint64_t total = 0;
    tree_walk_root_fd(fd, path, pre, plen, 1, 0, 1, 1, "tools", NULL, 0, NULL, &total);
    free(pre);
    if (close(fd) != 0) { fprintf(stderr, "tools: bytes failed\n"); exit(2); }
    write_u64_nl(1, total);
    return 0;
}
#endif

#ifdef FIRE_TOOLS_OP_SELECT
uint64_t fire_tools_select(const char *path, const char *filter) {
    int fd = tools_open_checked(path, 0);
    FireFault flt = { 0, 0 };
    jq_exec_fd(fd, (const uint8_t *)filter, strlen(filter), 1, 1, &flt, NULL);
    if (close(fd) != 0) { fprintf(stderr, "tools: cannot close input\n"); exit(2); }
    return 0;
}
#endif

#ifdef FIRE_TOOLS_OP_LINES
FireBuffer *fire_tools_lines(const FireBuffer *pathView, const FireBuffer *literalView) {
    FireFault flt = { 1, 0 };
    size_t pat_len = 0, path_len = 0;
    char *pat = view_extract(literalView, 4096, 1, &flt, &pat_len);
    if (!pat) return make_fire_pair(0, flt.err_code);
    char *path = view_extract(pathView, 1023, 0, &flt, &path_len);
    if (!path) { free(pat); return make_fire_pair(0, flt.err_code); }

    int fd = pinned_open(path, path_len, 0, &flt);
    free(path);
    if (fd < 0) { free(pat); return make_fire_pair(0, flt.err_code); }

    uint64_t hits = 0;
    (void)grep_stream_count(fd, (const uint8_t *)pat, pat_len, &hits, &flt);
    if (close(fd) != 0 && flt.err_code == 0) flt.err_code = 8;
    free(pat);
    return make_fire_pair(hits, flt.err_code);
}
#endif

#ifdef FIRE_TOOLS_OP_COLUMN
FireBuffer *fire_tools_column(const FireBuffer *pathView, uint64_t column, uint64_t sep) {
    FireFault flt = { 1, 0 };
    if (column == 0 || (sep != 0 && sep != 44)) return make_fire_pair(0, 7);
    size_t path_len = 0;
    char *path = view_extract(pathView, 1023, 0, &flt, &path_len);
    if (!path) return make_fire_pair(0, flt.err_code);

    int fd = pinned_open(path, path_len, 0, &flt);
    free(path);
    if (fd < 0) return make_fire_pair(0, flt.err_code);

    uint64_t total = 0;
    if (awk_pread_sum(fd, sep, column, &total, &flt) != 0 && flt.err_code == 0)
        (void)awk_stream_exec(fd, sep, column, &flt, &total);
    if (close(fd) != 0 && flt.err_code == 0) flt.err_code = 8;
    return make_fire_pair(total, flt.err_code);
}
#endif

#ifdef FIRE_TOOLS_OP_SIZE
FireBuffer *fire_tools_size(const FireBuffer *pathView) {
    FireFault flt = { 1, 0 };
    size_t path_len = 0;
    char *path = view_extract(pathView, 1023, 0, &flt, &path_len);
    if (!path) return make_fire_pair(0, flt.err_code);

    int fd = pinned_open(path, path_len, 1, &flt);
    free(path);
    if (fd < 0) return make_fire_pair(0, flt.err_code);

    uint64_t total = 0;
    tree_walk_root_fd(fd, ".", "./", 2, 1, 0, 1, 1, "tools", NULL, 0, &flt, &total);
    if (close(fd) != 0 && flt.err_code == 0) flt.err_code = 8;
    return make_fire_pair(total, flt.err_code);
}
#endif

#ifdef FIRE_TOOLS_OP_NAMES
FireBuffer *fire_tools_names(const FireBuffer *dirView, const FireBuffer *subView) {
    FireFault flt = { 1, 0 };
    size_t pat_len = 0, path_len = 0;
    char *pat = view_extract(subView, 4096, 2, &flt, &pat_len);
    if (!pat) return make_fire_pair(0, flt.err_code);
    char *path = view_extract(dirView, 1023, 0, &flt, &path_len);
    if (!path) { free(pat); return make_fire_pair(0, flt.err_code); }

    int fd = pinned_open(path, path_len, 1, &flt);
    free(path);
    if (fd < 0) { free(pat); return make_fire_pair(0, flt.err_code); }

    uint64_t count = 0;
    tree_walk_root_fd(fd, ".", "./", 2, 0, 1, 1, 1, "tools",
                      (const uint8_t *)pat, pat_len, &flt, &count);
    if (close(fd) != 0 && flt.err_code == 0) flt.err_code = 8;
    free(pat);
    return make_fire_pair(count, flt.err_code);
}
#endif

#if defined(FIRE_TOOLS_OP_JCOUNT) || defined(FIRE_TOOLS_OP_JSUM)
static FireBuffer *tools_json_agg(const FireBuffer *pathView, const FireBuffer *filtView, uint64_t eval_mode) {
    FireFault flt = { 1, 0 };
    size_t flen = 0, plen = 0;
    char *filt = view_extract(filtView, 4096, 2, &flt, &flen);
    if (!filt) return make_fire_pair(0, flt.err_code);

    uint32_t steps[195];
    uint64_t st_words[12];
    memset(st_words, 0, sizeof(st_words));
    FireAtomicWords st_a = { st_words, 12 };
    FireBytes filt_s = { (const uint8_t *)filt, (uint64_t)flen };
    FireMutWords steps_m = { steps, 195 };
    FireResult fr = fire_jq_filter(&filt_s, &steps_m, &st_a);
    if (!fr.ok || fr.value != 0 || st_words[2] != 0) {
        free(filt);
        return make_fire_pair(0, 7);
    }

    char *path = view_extract(pathView, 1023, 0, &flt, &plen);
    if (!path) { free(filt); return make_fire_pair(0, flt.err_code); }

    int fd = pinned_open(path, plen, 0, &flt);
    free(path);
    if (fd < 0) { free(filt); return make_fire_pair(0, flt.err_code); }

    uint64_t val = 0;
    jq_exec_fd(fd, (const uint8_t *)filt, flen, eval_mode, 0, &flt, &val);
    if (close(fd) != 0 && flt.err_code == 0) flt.err_code = 8;
    free(filt);
    return make_fire_pair(val, flt.err_code);
}
#endif

#ifdef FIRE_TOOLS_OP_JCOUNT
FireBuffer *fire_tools_jcount(const FireBuffer *pathView, const FireBuffer *filtView) {
    return tools_json_agg(pathView, filtView, 2);
}
#endif

#ifdef FIRE_TOOLS_OP_JSUM
FireBuffer *fire_tools_jsum(const FireBuffer *pathView, const FireBuffer *filtView) {
    return tools_json_agg(pathView, filtView, 3);
}
#endif

#endif // FIRE_TOOLS_RUNTIME
