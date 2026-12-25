// Thin portable POSIX/Darwin C11 OS runtime for pure-Fire standalone CLIs.
#define _DARWIN_C_SOURCE
#define _GNU_SOURCE
#include "os.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/attr.h>
enum { FIRE_VREG = 1, FIRE_VDIR = 2, FIRE_VLNK = 5 }; /* documented fsobj_type_t values from getattrlist(2) */
#define PIPE(ends) pipe(ends)
#define ONLY_THESE POSIX_SPAWN_CLOEXEC_DEFAULT /* a program gets no descriptors but those that are named */
#define CLOEXEC ""
#define QUIET(fd) fcntl(fd, F_SETNOSIGPIPE, 1) /* the signal would go to all threads, so none can block it */
#else
#include <sys/syscall.h>
#define PIPE(ends) pipe2(ends, O_CLOEXEC)
#define ONLY_THESE 0
#define CLOEXEC "e"
#define QUIET(fd) ((void)0)
#endif

enum { DIR_CHUNK = 64, DIR_CHUNKS = 1024, BULK_CAP = 65536, POOL_CAP = 131072 };
/* One slot per descriptor, and 128 bytes, a cache line on macOS, for each, so threads on different descriptors never
   contend. `own` is the stream that dir_readnames made and fire_os_close closes, `fp` the pipe of a command. */
typedef struct { pthread_mutex_t lock; _Atomic(DIR *) dp, own; _Atomic(FILE *) fp; uint32_t gen; char apart[124 - sizeof(pthread_mutex_t) - 3 * sizeof(DIR *)]; } DirSlot;
static uint64_t g_argc;
static const char *const *g_argv;
static DirSlot *g_dir_chunks[DIR_CHUNKS];
static uint64_t g_writes; /* low half: writes under way in any thread; high half: calls of fire_os_exit */

static _Noreturn void os_fatal(const char *s) { fprintf(stderr, "Fire os: %s\n", s); _Exit(1); }
static uint64_t map_errno(int e) {
    switch (e) {
        case ENOENT: return FIRE_OS_ERR_MISSING;
        case EACCES: case EPERM: case EROFS: return FIRE_OS_ERR_DENIED;
        case EINVAL: case EBADF: case ENAMETOOLONG: case ENOTDIR: case EISDIR: case ELOOP: case ESPIPE: case EFAULT: case ERANGE: return FIRE_OS_ERR_INVALID;
        default: return FIRE_OS_ERR_FAILURE;
    }
}
static uint64_t clamp_err(uint64_t err, int allow_missing, int allow_denied) {
    return (err == FIRE_OS_ERR_MISSING && !allow_missing) || (err == FIRE_OS_ERR_DENIED && !allow_denied) ? FIRE_OS_ERR_FAILURE : err;
}
/* Generated code reads both words right after the call and never frees the pair. */
static FireBuffer *make_pair(uint64_t v, uint64_t err) {
    static _Thread_local uint64_t pair[4] = {2, 0, 0, 0};
    pair[2] = v; pair[3] = err; return (FireBuffer *)pair;
}
static FireBuffer *invalid(void) { return make_pair(0, FIRE_OS_ERR_INVALID); }
/* No system takes a path of PATH_MAX bytes, which is 4096 at most: what does not fit is what it calls invalid. */
static uint64_t path_to_cstr(const FireBytes *path, char out[4096]) {
    if (!path || path->len >= 4096 || (path->len > 0 && (!path->ptr || memchr(path->ptr, 0, path->len)))) return FIRE_OS_ERR_INVALID;
    memcpy(out, path->len ? path->ptr : (const uint8_t *)"", path->len); out[path->len] = '\0'; return FIRE_OS_OK;
}
static void buf_ensure_cap(FireByteBuf *b, uint64_t need) {
    if (need > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf capacity overflow");
    if (need <= b->cap) return; /* `error` is the size of a mapping; one of a file has no capacity */
    uint64_t want = (b->error && b->len > need) ? b->len : need, cap = b->cap ? b->cap : 64;
    while (cap < want) cap = (cap <= FIRE_OS_MAX_BYTES / 2) ? cap * 2 : FIRE_OS_MAX_BYTES;
#ifdef MREMAP_MAYMOVE
    if (b->error && b->cap) {
        if ((b->data = mremap(b->data, (size_t)b->error, (size_t)cap, MREMAP_MAYMOVE)) == MAP_FAILED) os_fatal("cannot grow ByteBuf");
        b->cap = b->error = cap; return;
    }
#endif
    uint8_t *p = b->error ? malloc((size_t)cap) : realloc(b->data, (size_t)cap);
    if (!p) os_fatal("cannot grow ByteBuf");
    if (b->error) { if (b->len) memcpy(p, b->data, (size_t)b->len); munmap(b->data, (size_t)b->error); b->error = 0; }
    b->data = p; b->cap = cap;
}

/* Cli */
void fire_os_init_args(int argc, char **argv) { g_argc = (argc > 0 && argv) ? (uint64_t)argc : 0; g_argv = (argc > 0 && argv) ? (const char *const *)argv : NULL; }
uint64_t fire_os_argc(void) { return g_argc; }
const char *fire_os_argv_raw(uint64_t i) { return (i < g_argc && g_argv) ? g_argv[i] : NULL; }
FireByteBuf *fire_os_arg_copy(uint64_t i, FireByteBuf *dst) {
    if (i >= g_argc || !g_argv) os_fatal("argv index out of bounds");
    const char *s = g_argv[i] ? g_argv[i] : ""; FireByteBuf *out = dst ? dst : fire_os_buf_alloc(0);
    out->len = 0; return fire_os_buf_append(out, &(FireBytes){(const uint8_t *)s, strlen(s)});
}
/* The processors this process may run on. */
uint64_t fire_os_cpus(void) {
#ifdef __linux__
    cpu_set_t set; if (sched_getaffinity(0, sizeof(set), &set) == 0) return (uint64_t)CPU_COUNT(&set);
#endif
    long n = sysconf(_SC_NPROCESSORS_ONLN); return n > 0 ? (uint64_t)n : 1;
}
_Noreturn void fire_os_stop(const FireBytes *m) {
    fflush(NULL); fputs("Fire: check failed in ", stderr); fwrite(m->ptr, 1, (size_t)m->len, stderr); fputc('\n', stderr); fflush(stderr); _Exit(EXIT_FAILURE);
}
_Noreturn void fire_os_exit(uint64_t code) { /* the first call ends the process, once the writes of other threads are complete */
    if (__atomic_fetch_add(&g_writes, 1ULL << 32, __ATOMIC_SEQ_CST) >> 32) for (;;) pause();
    while ((uint32_t)__atomic_load_n(&g_writes, __ATOMIC_SEQ_CST)) nanosleep(&(struct timespec){0, 50000}, NULL);
    fflush(NULL); exit((int)(code & 0xffU));
}

/* ByteBuf */
typedef struct BufPool { FireByteBuf *b[8]; uint32_t n; struct BufPool *next; } BufPool;
static _Thread_local BufPool *g_pool;
/* The key hands the pool of a thread that ends to the next that starts: unmapping it would interrupt all that still run. */
static struct { pthread_mutex_t lock; pthread_key_t key; int made; BufPool *spare; } g_pools = { .lock = PTHREAD_MUTEX_INITIALIZER };
static void pool_end(void *p) { BufPool *pl = p; g_pool = NULL; pthread_mutex_lock(&g_pools.lock); pl->next = g_pools.spare; g_pools.spare = pl; pthread_mutex_unlock(&g_pools.lock); }
static BufPool *pool_open(void) {
    pthread_mutex_lock(&g_pools.lock); BufPool *pl = g_pools.spare ? g_pools.spare : calloc(1, sizeof(*pl));
    if (!g_pools.made) g_pools.made = !pthread_key_create(&g_pools.key, pool_end);
    if (!pl || !g_pools.made || pthread_setspecific(g_pools.key, pl)) os_fatal("cannot allocate buffer pool");
    g_pools.spare = pl->next; pthread_mutex_unlock(&g_pools.lock); return (g_pool = pl);
}
static inline BufPool *pool(void) { return g_pool ? g_pool : pool_open(); }
FireByteBuf *fire_os_buf_fill(uint64_t len, uint64_t v) {
    if (len > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf size overflow");
    BufPool *pl = pool(); FireByteBuf *b = len <= BULK_CAP && pl->n > 0 ? pl->b[--pl->n] : calloc(1, sizeof(FireByteBuf));
    if (!b) os_fatal("cannot allocate ByteBuf"); else { b->len = b->error = 0; v &= 0xffU; }
    if (len > BULK_CAP && !v) { /* zero pages that take no memory before they are used */
#ifdef MREMAP_MAYMOVE /* large ones come from the kernel itself: some C libraries clear even fresh pages in calloc */
        if (len >= 1ULL << 20) {
            if ((b->data = mmap(NULL, (size_t)len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)) == MAP_FAILED) os_fatal("cannot allocate ByteBuf data");
            if (len >= 1ULL << 28) madvise(b->data, (size_t)len, MADV_HUGEPAGE); /* advice: far fewer page faults and TLB misses */
            b->error = len;
        } else
#endif
        if (!(b->data = calloc(1, (size_t)len))) os_fatal("cannot allocate ByteBuf data");
        b->cap = len;
    } else if (len > 0) { buf_ensure_cap(b, len); memset(b->data, (int)v, (size_t)len); }
    b->len = len; return b;
}
FireByteBuf *fire_os_buf_alloc(uint64_t len) { return fire_os_buf_fill(len, 0); }
FireByteBuf *fire_os_buf_grow(FireByteBuf *b, uint64_t n) {
    if (n > b->len) { buf_ensure_cap(b, n); memset(b->data + b->len, 0, (size_t)(n - b->len)); b->len = n; }
    return b;
}
FireByteBuf *fire_os_buf_reserve(FireByteBuf *b, uint64_t cap) { if (cap > b->cap) buf_ensure_cap(b, cap); return b; }
uint64_t fire_os_buf_free(FireByteBuf *b) {
    if (!b) return 0;
    BufPool *pl = pool();
    if (!b->error && b->cap > 0 && b->cap <= POOL_CAP && pl->n < 8) { pl->b[pl->n++] = b; return 0; }
    if (b->error) munmap(b->data, (size_t)b->error); else free(b->data);
    free(b); return 0;
}
FireByteBuf *fire_os_buf_copy(FireByteBuf *dst, uint64_t d, const FireBytes *src, uint64_t s, uint64_t n) {
    if (!dst || !src || d > dst->len || n > dst->len - d || s > src->len || n > src->len - s ||
        (n > 0 && (!dst->data || !src->ptr))) os_fatal("ByteBuf copy out of bounds");
    if (n > 0) memmove(dst->data + d, src->ptr + s, (size_t)n);
    return dst;
}
FireByteBuf *fire_os_buf_append(FireByteBuf *b, const FireBytes *src) {
    if (!b || !src || (src->len > 0 && !src->ptr)) os_fatal("ByteBuf append invalid");
    if (src->len == 0) return b;
    if (b->len > FIRE_OS_MAX_BYTES || src->len > FIRE_OS_MAX_BYTES - b->len) os_fatal("ByteBuf size overflow");
    buf_ensure_cap(b, b->len + src->len); memcpy(b->data + b->len, src->ptr, src->len); b->len += src->len; return b;
}
/* These two are only called when there is no room. */
FireByteBuf *fire_os_buf_push(FireByteBuf *b, uint64_t byte) { return fire_os_buf_append(b, &(FireBytes){&(uint8_t){(uint8_t)byte}, 1}); }
FireByteBuf *fire_os_buf_push64(FireByteBuf *b, uint64_t val) { return fire_os_buf_append(b, &(FireBytes){(const uint8_t *)&val, 8}); }

/* Appends the environment, each NAME=value with its NUL. */
extern char **environ;
uint64_t fire_os_environ(FireByteBuf *dst) {
    uint64_t n = 0;
    for (char **e = environ; e && *e; ++e, ++n) fire_os_buf_append(dst, &(FireBytes){(uint8_t *)*e, strlen(*e) + 1});
    return n;
}

/* Io */
uint64_t fire_os_now_us(void) { struct timespec t; clock_gettime(CLOCK_REALTIME, &t); return (uint64_t)t.tv_sec * 1000000 + (uint64_t)t.tv_nsec / 1000; }
uint64_t fire_os_clock_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}
uint64_t fire_os_now(void) { return fire_os_now_us() / 1000000; }
uint64_t fire_os_errno(void) { return (uint64_t)errno; }
uint64_t fire_os_ignore_sigpipe(void) { signal(SIGPIPE, SIG_IGN); return 0; }
uint64_t fire_os_chdir(const FireBytes *path) { char name[4096]; uint64_t err = path_to_cstr(path, name); return err ? err : chdir(name) ? map_errno(errno) : 0; }
static int translate_flags(uint64_t flags) {
    uint64_t acc = flags & FIRE_O_ACCMODE; if (flags > 1023 || acc == 3) return -1;
    return O_CLOEXEC | (acc == FIRE_O_RDONLY ? O_RDONLY : acc == FIRE_O_WRONLY ? O_WRONLY : O_RDWR) |
        (flags & FIRE_O_CREAT ? O_CREAT : 0) | (flags & FIRE_O_EXCL ? O_EXCL : 0) | (flags & FIRE_O_TRUNC ? O_TRUNC : 0) |
        (flags & FIRE_O_APPEND ? O_APPEND : 0) | (flags & FIRE_O_DIRECTORY ? O_DIRECTORY : 0) |
        (flags & FIRE_O_NOFOLLOW ? O_NOFOLLOW : 0) | (flags & FIRE_O_NONBLOCK ? O_NONBLOCK : 0);
}
static int parse_dirfd(uint64_t dfd) { return dfd == FIRE_OS_AT_FDCWD ? AT_FDCWD : dfd > INT_MAX ? -1 : (int)dfd; }
FireBuffer *fire_os_openat(uint64_t dirfd, const FireBytes *path, uint64_t flags, uint64_t mode) {
    char name[4096]; int dfd = parse_dirfd(dirfd), oflags = translate_flags(flags), fd;
    if (dfd == -1 || oflags == -1 || path_to_cstr(path, name)) return invalid();
    do fd = openat(dfd, name, oflags, (mode_t)(mode & 07777U)); while (fd < 0 && errno == EINTR);
    return fd < 0 ? make_pair(0, map_errno(errno)) : make_pair((uint64_t)fd, 0);
}
FireBuffer *fire_os_open(const FireBytes *p, uint64_t f, uint64_t m) { return fire_os_openat(FIRE_OS_AT_FDCWD, p, f, m); }
static DirSlot *dir_slot(int fd, int create) {
    if (fd < 0 || fd >= DIR_CHUNK * DIR_CHUNKS) return NULL;
    DirSlot **at = &g_dir_chunks[fd / DIR_CHUNK], *ch = __atomic_load_n(at, __ATOMIC_ACQUIRE);
    if (!ch && create) {
        DirSlot *fresh = calloc(DIR_CHUNK, sizeof(*fresh)); if (!fresh) return NULL;
        for (int i = 0; i < DIR_CHUNK; ++i) { pthread_mutex_init(&fresh[i].lock, NULL); fresh[i].gen = 1; }
        if (__atomic_compare_exchange_n(at, &ch, fresh, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) ch = fresh; else free(fresh);
    }
    return ch ? &ch[fd % DIR_CHUNK] : NULL;
}
uint64_t fire_os_close(uint64_t fd) {
    if (fd <= 2 || fd > INT_MAX) return FIRE_OS_ERR_INVALID;
    DirSlot *s = dir_slot((int)fd, 0); if (s && !s->dp && !s->own && !s->fp) s = NULL; /* no stream has most of them: nothing to lock */
    if (s) pthread_mutex_lock(&s->lock);
    int owned = s && (s->dp || s->fp), rc, saved; DIR *own = s ? s->own : NULL; /* only closedir or pclose may close a stream's fd */
    if (own) s->own = NULL;
    rc = owned ? 0 : own ? closedir(own) : close((int)fd); saved = errno;
    if (s) pthread_mutex_unlock(&s->lock);
    return owned ? FIRE_OS_ERR_INVALID : rc ? clamp_err(map_errno(saved), 0, 0) : 0;
}

static FireBuffer *do_io(int kind, uint64_t fd, void *buf, uint64_t len, uint64_t off) {
    if (fd > INT_MAX || (len > 0 && !buf) || (kind & 1 && off > (uint64_t)INT64_MAX)) return invalid();
    uint8_t dummy = 0; void *p = len ? buf : &dummy;
    size_t n = len > INT_MAX ? INT_MAX : len; ssize_t rc;
    if (kind == 2 && __atomic_fetch_add(&g_writes, 1, __ATOMIC_SEQ_CST) >> 32) { __atomic_fetch_sub(&g_writes, 1, __ATOMIC_SEQ_CST); for (;;) pause(); }
    do { rc = (kind == 0) ? read((int)fd, p, n) : (kind == 1) ? pread((int)fd, p, n, (off_t)off) : (kind == 2) ? write((int)fd, p, n) : lseek((int)fd, (off_t)off, len == 0 ? SEEK_SET : len == 1 ? SEEK_CUR : len == 2 ? SEEK_END : SEEK_HOLE); }
    while (rc < 0 && errno == EINTR);
    if (kind == 2) __atomic_fetch_sub(&g_writes, 1, __ATOMIC_SEQ_CST);
    return rc < 0 ? make_pair(0, clamp_err(map_errno(errno), 0, 1)) : make_pair((uint64_t)rc, 0);
}
FireBuffer *fire_os_read(uint64_t fd, const FireMutBytes *d) { return d ? do_io(0, fd, d->ptr, d->len, 0) : invalid(); }
FireBuffer *fire_os_pread(uint64_t fd, const FireMutBytes *d, uint64_t off) { return d ? do_io(1, fd, d->ptr, d->len, off) : invalid(); }
FireBuffer *fire_os_seek(uint64_t fd, uint64_t off, uint64_t from) { return from < 4 ? do_io(3, fd, "", from, off) : invalid(); }
FireBuffer *fire_os_write(uint64_t fd, const FireBytes *s) { return s ? do_io(2, fd, (void *)(uintptr_t)s->ptr, s->len, 0) : invalid(); }

FireBuffer *fire_os_map_file(uint64_t fd) {
    struct stat st; if (fd > INT_MAX) return invalid();
    int bad = fstat((int)fd, &st); uint64_t sz = bad || st.st_size < 0 ? 0 : (uint64_t)st.st_size;
    if (!bad && (!S_ISREG(st.st_mode) || sz > FIRE_OS_MAX_BYTES)) return invalid();
    void *m = bad ? MAP_FAILED : sz ? mmap(NULL, sz, PROT_READ | PROT_WRITE, MAP_PRIVATE, (int)fd, 0) : NULL;
    if (m == MAP_FAILED) return make_pair(0, clamp_err(map_errno(errno), 0, 1));
    FireByteBuf *b = sz ? calloc(1, sizeof(*b)) : fire_os_buf_alloc(0); if (!b) { munmap(m, sz); return make_pair(0, FIRE_OS_ERR_FAILURE); }
    if (sz) *b = (FireByteBuf){m, sz, 0, sz};
    return make_pair((uint64_t)(uintptr_t)b, 0);
}
static uint64_t copy_path(FireByteBuf *dst, char *path) {
    dst->len = 0;
    if (!path) return map_errno(errno);
    fire_os_buf_append(dst, &(FireBytes){(const uint8_t *)path, strlen(path)}); free(path); return 0;
}
uint64_t fire_os_getcwd(FireByteBuf *dst) { return dst ? clamp_err(copy_path(dst, getcwd(NULL, 0)), 0, 0) : FIRE_OS_ERR_INVALID; }
uint64_t fire_os_realpath(const FireBytes *path, FireByteBuf *dst) {
    if (!dst) return FIRE_OS_ERR_INVALID;
    char name[4096]; dst->len = 0;
    return path_to_cstr(path, name) ? FIRE_OS_ERR_INVALID : copy_path(dst, realpath(name, NULL));
}

static uint64_t finish_stat(uint64_t err, struct stat *st, FireStat *out) { /* nothing reads *st after an error */
    if (err) { memset(out, 0, sizeof(*out)); return err; }
    out->dev = st->st_dev; out->ino = st->st_ino; out->mode = st->st_mode; out->nlink = st->st_nlink;
    out->size = st->st_size >= 0 ? (uint64_t)st->st_size : 0; out->blocks = st->st_blocks >= 0 ? (uint64_t)st->st_blocks : 0;
    out->mtime_sec = st->st_mtime; out->owner = (uint64_t)st->st_gid << 32 | st->st_uid;
    out->atime_sec = st->st_atime; out->ctime_sec = st->st_ctime;
#ifdef __APPLE__
    out->atime_nsec = st->st_atimespec.tv_nsec; out->mtime_nsec = st->st_mtimespec.tv_nsec; out->ctime_nsec = st->st_ctimespec.tv_nsec;
#else
    out->atime_nsec = st->st_atim.tv_nsec; out->mtime_nsec = st->st_mtim.tv_nsec; out->ctime_nsec = st->st_ctim.tv_nsec;
#endif
    out->kind = (st->st_mode & S_IFMT) >> 12; return 0; /* the type bits are the d_type values, shifted */
}
uint64_t fire_os_fstat(uint64_t fd, FireStat *out) {
    struct stat st; if (!out) return FIRE_OS_ERR_INVALID;
    return finish_stat(fd > INT_MAX ? FIRE_OS_ERR_INVALID : fstat((int)fd, &st) ? clamp_err(map_errno(errno), 0, 0) : 0, &st, out);
}
uint64_t fire_os_fstatat(uint64_t dirfd, const FireBytes *path, FireStat *out, uint64_t flags) {
    char name[4096]; struct stat st; int dfd = parse_dirfd(dirfd); if (!out) return FIRE_OS_ERR_INVALID;
    if (dfd == -1 || (flags & ~(uint64_t)FIRE_AT_SYMLINK_NOFOLLOW) || path_to_cstr(path, name)) return finish_stat(FIRE_OS_ERR_INVALID, &st, out);
    return finish_stat(fstatat(dfd, name, &st, flags ? AT_SYMLINK_NOFOLLOW : 0) ? map_errno(errno) : 0, &st, out);
}
uint64_t fire_os_faccessat(uint64_t dirfd, const FireBytes *path, uint64_t access) {
    char name[4096]; int dfd = parse_dirfd(dirfd), ask = (access & FIRE_ACCESS_READ ? R_OK : 0) | (access & FIRE_ACCESS_WRITE ? W_OK : 0) | (access & FIRE_ACCESS_EXECUTE ? X_OK : 0);
    if (dfd == -1 || access > 7 || path_to_cstr(path, name)) return FIRE_OS_ERR_INVALID;
    return faccessat(dfd, name, ask, AT_EACCESS) ? map_errno(errno) : 0;
}
uint64_t fire_os_lstat(const FireBytes *p, FireStat *out) { return fire_os_fstatat(FIRE_OS_AT_FDCWD, p, out, FIRE_AT_SYMLINK_NOFOLLOW); }
uint64_t fire_os_isatty(uint64_t fd) { return fd <= INT_MAX && isatty((int)fd) == 1; }

/* Dir */
/* A handle is generation << 32 | fd: a closed or invented one never matches its slot. */
static DirSlot *acquire(uint64_t h, int proc) {
    DirSlot *s = (h & 0xffffffffU) > INT_MAX ? NULL : dir_slot((int)(h & 0xffffffffU), 0);
    if (!s) return NULL; else pthread_mutex_lock(&s->lock);
    if ((proc ? s->fp != NULL : s->dp != NULL) && s->gen == h >> 32) return s;
    pthread_mutex_unlock(&s->lock); return NULL;
}
static FireBuffer *dir_adopt(int fd) {
    DirSlot *s = dir_slot(fd, 1); if (!s) return make_pair(0, FIRE_OS_ERR_FAILURE);
    pthread_mutex_lock(&s->lock); int taken = s->dp || s->own, saved = 0;
    if (!taken && !(s->dp = fdopendir(fd))) saved = errno;
    uint64_t h = ((uint64_t)s->gen << 32) | (uint64_t)fd; pthread_mutex_unlock(&s->lock);
    return taken ? invalid() : saved ? make_pair(0, clamp_err(map_errno(saved), 0, 0)) : make_pair(h, 0);
}
FireBuffer *fire_os_opendir(const FireBytes *path) {
    FireBuffer *r = fire_os_openat(FIRE_OS_AT_FDCWD, path, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0); if (r->words[1]) return r;
    int fd = (int)r->words[0]; if ((r = dir_adopt(fd))->words[1]) close(fd);
    return r;
}
FireBuffer *fire_os_fdopendir(uint64_t fd) { return fd <= 2 || fd > INT_MAX ? invalid() : dir_adopt((int)fd); }
FireBuffer *fire_os_dirfd(uint64_t h) { /* the low half of a handle that is good */
    DirSlot *s = acquire(h, 0); if (s) pthread_mutex_unlock(&s->lock); return s ? make_pair(h & 0xffffffffU, 0) : invalid();
}
FireBuffer *fire_os_readdir(uint64_t h, FireByteBuf *out) {
    if (!out) return invalid();
    out->len = 0; DirSlot *s = acquire(h, 0); if (!s) return invalid();
    errno = 0; struct dirent *de = readdir(s->dp); uint64_t err = de || !errno ? 0 : clamp_err(map_errno(errno), 0, 0);
    if (de) fire_os_buf_append(out, &(FireBytes){(const uint8_t *)de->d_name, strlen(de->d_name)});
    uint64_t tag = de ? 1ULL + de->d_type : 0; pthread_mutex_unlock(&s->lock); return make_pair(tag, err);
}
/* The name has at least one byte and is in a buffer that goes on for 7 more, which may be `dst` further on. */
static void pack_rec(FireByteBuf *dst, const uint64_t hdr[8], const char *name) {
    uint64_t n = hdr[7], size = 64 + ((n + 7ULL) & ~7ULL), w, k = 0;
    if (dst->len + size > dst->cap) buf_ensure_cap(dst, dst->len + size);
    uint8_t *p = dst->data + dst->len; dst->len += size;
    for (; k + 8 < n; k += 8) { memcpy(&w, name + k, 8); memcpy(p + 64 + k, &w, 8); }
    memcpy(&w, name + k, 8); w &= ~0ULL >> (64 - 8 * (n - k)); memcpy(p + 64 + k, &w, 8); memcpy(p, hdr, 64);
}
static int is_dot(const char *n, uint64_t len) { return n[0] == '.' && (len == 1 || (len == 2 && n[1] == '.')); }
static int pack_stat_rec(FireByteBuf *dst, uint64_t fd, const char *name, uint64_t n) {
    FireStat f; if (fire_os_fstatat(fd, &(FireBytes){(const uint8_t *)name, n}, &f, FIRE_AT_SYMLINK_NOFOLLOW)) return 0;
    if (f.kind == FIRE_DT_DIR) f.nlink = f.size = 0;
    pack_rec(dst, (uint64_t[]){f.kind, f.mode, f.nlink, f.dev, f.ino, f.size, f.blocks, n}, name); return 1;
}
#ifdef __APPLE__
/* What getattrlistbulk gives for an entry of which it gives all that is asked for, after its size and the bits. */
typedef struct __attribute__((packed)) {
    attrreference_t name; dev_t dev; uint32_t obj, access, flags; uint64_t ino;
    union { struct __attribute__((packed)) { uint32_t inside, mount; int64_t alloc; } dir;
            struct __attribute__((packed)) { uint32_t links; int64_t size, alloc; } file; } of;
} BulkEntry;
static uint64_t readbulk_apple(int fd, FireByteBuf *dst, uint64_t *err) {
    const uint32_t nc = ATTR_CMN_DEVID | ATTR_CMN_OBJTYPE | ATTR_CMN_ACCESSMASK | ATTR_CMN_FLAGS | ATTR_CMN_FILEID,
                   nd = ATTR_DIR_ENTRYCOUNT | ATTR_DIR_MOUNTSTATUS | ATTR_DIR_ALLOCSIZE, nf = ATTR_FILE_LINKCOUNT | ATTR_FILE_TOTALSIZE | ATTR_FILE_ALLOCSIZE;
    struct attrlist al = {ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_ERROR | ATTR_CMN_NAME | nc, 0, nd, nf, 0};
    /* Read into the second half, but for 8 bytes (see pack_rec). No record gets twice as long, so those made of it never
       reach what is left. The pool keeps a buffer of this size, so one lasts for a whole walk. */
    enum { HALF = BULK_CAP / 2 }; buf_ensure_cap(dst, BULK_CAP);
    const char *raw = (char *)dst->data + HALF, *end = raw + HALF - 8; int nent; uint64_t count = 0;
    while (!count && !*err && (nent = getattrlistbulk(fd, &al, dst->data + HALF, HALF - 8, 0)) != 0) {
        if (nent < 0) { *err = clamp_err(map_errno(errno), 0, 0); break; }
        const char *cur = raw;
        for (int i = 0; i < nent && end - cur >= 4; ++i) {
            uint32_t elen, bad = 0; memcpy(&elen, cur, 4);
            if (elen < 36 || elen > (size_t)(end - cur)) { *err = FIRE_OS_ERR_FAILURE; break; }
            const char *entry = cur, *p = cur + 24; cur += elen;
            attribute_set_t r; memcpy(&r, entry + 4, sizeof(r));
            if (r.commonattr & ATTR_CMN_ERROR) { memcpy(&bad, p, 4); p += 4; }
            BulkEntry e; memcpy(&e.name, p, sizeof(e.name));
            int64_t at = p - entry + e.name.attr_dataoffset, n = (int64_t)e.name.attr_length - 1;
            if (!(r.commonattr & ATTR_CMN_NAME) || at < 0 || n <= 0 || at + n >= elen || entry[at + n]) continue;
            int dir = r.dirattr == nd && !r.fileattr;
            if (!bad && (r.commonattr & nc) == nc && (dir || (r.fileattr == nf && !r.dirattr)) && (size_t)(cur - p) >= sizeof(e)) {
                memcpy(&e, p, sizeof(e));
                /* A mount point or a firmlink leads to another directory than the one described here. */
                bad = dir ? e.obj != FIRE_VDIR || e.of.dir.mount || (e.flags & SF_FIRMLINK) : e.obj != FIRE_VREG && e.obj != FIRE_VLNK;
            } else bad = 1;
            if (!bad) {
                uint64_t kind = dir ? FIRE_DT_DIR : e.obj == FIRE_VREG ? FIRE_DT_REG : FIRE_DT_LNK;
                int64_t size = dir ? (int64_t)e.of.dir.inside + 1 : e.of.file.size, alloc = dir ? e.of.dir.alloc : e.of.file.alloc;
                pack_rec(dst, (uint64_t[]){kind, kind << 12 | (e.access & 07777U), dir ? 0 : e.of.file.links, (uint64_t)e.dev, e.ino,
                    size > 0 ? (uint64_t)size : 0, alloc > 0 ? ((uint64_t)alloc + 511) / 512 : 0, (uint64_t)n}, entry + at); ++count;
            } else count += (uint64_t)pack_stat_rec(dst, (uint64_t)fd, entry + at, (uint64_t)n);
        }
    }
    return count;
}
#endif
/* The next entries of the open directory fd, each with its stat. */
FireBuffer *fire_os_dir_readbulk(uint64_t fd, FireByteBuf *dst) {
    if (!dst || fd > INT_MAX) return invalid();
    uint64_t count = 0, err = 0; dst->len = 0;
#ifdef __APPLE__
    count = readbulk_apple((int)fd, dst, &err);
#else
    FireByteBuf *names = fire_os_buf_alloc(0); err = fire_os_dir_readnames(fd, names)->words[1];
    for (uint64_t at = 0, n; at < names->len; at += 8 + ((n + 7ULL) & ~7ULL)) {
        memcpy(&n, names->data + at, 8); n >>= 8; count += (uint64_t)pack_stat_rec(dst, fd, (char *)names->data + at + 8, n);
    }
    fire_os_buf_free(names);
#endif
    return err ? make_pair(0, err) : make_pair(count, 0);
}
/* Appends all that is left of the open directory fd. */
FireBuffer *fire_os_dir_readnames(uint64_t fd, FireByteBuf *dst) {
    if (!dst || fd > INT_MAX || dst->len % 8) return invalid();
    uint64_t count = 0; int err = 0; const struct dirent *de;
#ifdef __linux__
    for (long got = 1; got > 0;) { /* packed in place, since no record gets longer; 8 bytes are left to read past the last */
        buf_ensure_cap(dst, dst->len + (dst->len ? 32768 : BULK_CAP)); uint8_t *in = dst->data + dst->len, *out = in, *end = in;
        if ((got = syscall(SYS_getdents64, (int)fd, in, 32760)) < 0) err = errno; else end += got;
        while (in < end) {
            de = (void *)in; const char *s = de->d_name; uint64_t tag = de->d_type, n = 0, w, z; in += de->d_reclen;
            if (s[0] == '.' && is_dot(s, strlen(s))) continue;
            for (;; n += 8) { /* the lowest bit of z is the top bit of the first zero byte of w */
                memcpy(&w, s + n, 8); z = (w - 0x0101010101010101ULL) & ~w & 0x8080808080808080ULL;
                if (z) w &= ((z & -z) >> 7) - 1;
                memcpy(out + 8 + n, &w, 8); if (z) break;
            }
            n += (uint64_t)__builtin_ctzll(z) >> 3; tag |= n << 8; memcpy(out, &tag, 8); out += 8 + ((n + 7) & ~7ULL); ++count;
        }
        dst->len = (uint64_t)(out - dst->data);
    }
#else
    /* The stream stays until fire_os_close: it cannot be closed without the descriptor. */
    DirSlot *slot = dir_slot((int)fd, 1); if (!slot) return make_pair(0, FIRE_OS_ERR_FAILURE); else pthread_mutex_lock(&slot->lock);
    DIR *dp = slot->dp ? slot->dp : slot->own ? slot->own : (slot->own = fdopendir((int)fd)); int *e = &errno; /* a call per directory, not per name */
    while (dp && (*e = 0, de = readdir(dp))) {
        const uint64_t n = de->d_namlen, tag = n << 8 | de->d_type; const char *s = (const char *)de + offsetof(struct dirent, d_name);
        if (n == 0 || is_dot(s, n)) continue; else if (dst->cap - dst->len < n + 15) buf_ensure_cap(dst, dst->len + BULK_CAP);
        uint8_t *out = dst->data + dst->len; uint64_t w; dst->len += 8 + ((n + 7) & ~7ULL); ++count; memcpy(out, &tag, 8);
        for (uint64_t i = 0; i + 8 < n; i += 8) memcpy(out + 8 + i, s + i, 8); /* then the last 1 to 8 bytes: other fields precede a short name */
        memcpy(&w, s + n - 8, 8); w >>= 56 - (n - 1) % 8 * 8; memcpy(out + 8 + (n - 1) / 8 * 8, &w, 8);
    }
    err = errno; pthread_mutex_unlock(&slot->lock);
#endif
    return err ? make_pair(0, clamp_err(map_errno(err), 0, 0)) : make_pair(count, 0);
}
static int finish(uint64_t h, int proc) {
    DirSlot *s = acquire(h, proc); if (!s) { errno = EBADF; return -1; }
    DIR *dp = s->dp; FILE *fp = s->fp; s->dp = NULL; s->fp = NULL; if (++s->gen == 0) s->gen = 1;
    int rc = proc ? pclose(fp) : closedir(dp), saved = errno; pthread_mutex_unlock(&s->lock); /* not earlier: the fd may be reused at once */
    errno = saved; return rc;
}
uint64_t fire_os_closedir(uint64_t h) { return finish(h, 0) ? clamp_err(map_errno(errno), 0, 0) : 0; }

/* Proc */
/* The pipe of a command has such a handle too, whose low half is the descriptor to read. A command ends with a NUL. The status
   is that of waitpid: 256 times the exit code, or the signal. */
static int is_command(const FireBytes *c) { return c && c->len && memchr(c->ptr, 0, c->len); }
static FireBuffer *waited(int rc) { return rc < 0 ? make_pair(0, clamp_err(map_errno(errno), 0, 0)) : make_pair((uint64_t)rc, 0); }
FireBuffer *fire_os_popen(const FireBytes *cmd, uint64_t out) {
    if (out > 1 || !is_command(cmd)) return invalid();
    FILE *fp = popen((const char *)cmd->ptr, out ? "w" CLOEXEC : "r" CLOEXEC); if (!fp) return waited(-1);
    DirSlot *s = dir_slot(fileno(fp), 1); if (!s) { pclose(fp); return make_pair(0, FIRE_OS_ERR_FAILURE); }
    fcntl(fileno(fp), F_SETFD, FD_CLOEXEC); QUIET(fileno(fp)); s->fp = fp; return make_pair((uint64_t)s->gen << 32 | (uint64_t)fileno(fp), 0);
}
FireBuffer *fire_os_pclose(uint64_t h) { return waited(finish(h, 1)); }
FireBuffer *fire_os_pipe_write(uint64_t h, const FireBytes *src) { /* that nobody reads any more is an error here, no signal */
    DirSlot *s = acquire(h, 1); if (!s) return invalid();
    sigset_t pipes, old, now; sigemptyset(&pipes); sigaddset(&pipes, SIGPIPE); pthread_sigmask(SIG_BLOCK, &pipes, &old);
    FireBuffer *r = fire_os_write(h & 0xffffffffU, src); int sig; /* the signal is for this thread, so it is taken here */
    if (!sigpending(&now) && sigismember(&now, SIGPIPE)) sigwait(&pipes, &sig);
    pthread_sigmask(SIG_SETMASK, &old, NULL); pthread_mutex_unlock(&s->lock); return r;
}
FireBuffer *fire_os_run(const FireBytes *argv, uint64_t capture, FireByteBuf *out, FireByteBuf *err) {
    if (!argv || !argv->len || argv->ptr[argv->len - 1] || capture > 1 || !out || !err) return invalid();
    posix_spawn_file_actions_t io; posix_spawnattr_t how; sigset_t none, pipes; pid_t pid = 0; int ends[4] = {-1, -1, -1, -1}, status = 0, rc = 0;
    if (capture && (PIPE(ends) || PIPE(ends + 2))) rc = errno;
    FireByteBuf *args = fire_os_buf_alloc(0), *to[2] = {out, err};
    for (uint64_t at = 0; at < argv->len; at += strlen((const char *)argv->ptr + at) + 1) fire_os_buf_push64(args, (uintptr_t)(argv->ptr + at));
    fire_os_buf_push64(args, 0); sigemptyset(&none); sigemptyset(&pipes); sigaddset(&pipes, SIGPIPE);
    if (posix_spawn_file_actions_init(&io) || posix_spawnattr_init(&how)) os_fatal("cannot start a program");
    posix_spawnattr_setflags(&how, (short)(POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF | (capture ? ONLY_THESE : 0)));
    posix_spawnattr_setsigmask(&how, &none); posix_spawnattr_setsigdefault(&how, &pipes); /* as if this process had left the signals alone */
    if (capture) { posix_spawn_file_actions_addopen(&io, 0, "/dev/null", O_RDONLY, 0); posix_spawn_file_actions_adddup2(&io, ends[1], 1); posix_spawn_file_actions_adddup2(&io, ends[3], 2); }
    if (!rc) rc = posix_spawnp(&pid, *(char **)args->data, &io, &how, (char **)args->data, environ);
    posix_spawn_file_actions_destroy(&io); posix_spawnattr_destroy(&how); fire_os_buf_free(args);
    if (capture) { close(ends[1]); close(ends[3]); }
    struct pollfd in[2] = {{ends[0], POLLIN, 0}, {ends[2], POLLIN, 0}};
    for (int left = rc || !capture ? 0 : 2; left;) if (poll(in, 2, -1) >= 0) for (int i = 0; i < 2; ++i) if (in[i].revents) {
        buf_ensure_cap(to[i], to[i]->len + 32768); ssize_t n = read(in[i].fd, to[i]->data + to[i]->len, 32768);
        if (n > 0) to[i]->len += (uint64_t)n; else if (n == 0 || errno != EINTR) { in[i].fd = -1; --left; }
    }
    if (capture) { close(ends[0]); close(ends[2]); }
    while (!rc && waitpid(pid, &status, 0) < 0) if (errno != EINTR) rc = errno;
    return rc ? make_pair(0, map_errno(errno = rc)) : make_pair((uint64_t)status, 0);
}
FireBuffer *fire_os_system(const FireBytes *cmd) { return is_command(cmd) ? waited(system((const char *)cmd->ptr)) : invalid(); }
