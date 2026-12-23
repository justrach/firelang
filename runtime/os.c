// Thin portable POSIX/Darwin C11 OS runtime for pure-Fire standalone CLIs.
#ifdef __APPLE__
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE
#endif
#else
#define _DEFAULT_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include "os.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/attr.h>
enum { FIRE_VREG = 1, FIRE_VLNK = 5 }; /* documented fsobj_type_t values from getattrlist(2) */
#endif

enum { DIR_CHUNK = 64, DIR_CHUNKS = 256, DIR_MAX = DIR_CHUNK * DIR_CHUNKS, BULK_CAP = 65536 };
typedef struct { pthread_mutex_t lock; DIR *dp; int fd; uint32_t gen; } DirSlot;
static uint64_t g_argc;
static const char *const *g_argv;
static pthread_mutex_t g_dir_lock = PTHREAD_MUTEX_INITIALIZER;
static DirSlot *g_dir_chunks[DIR_CHUNKS];

static _Noreturn void os_fatal(const char *s) { fprintf(stderr, "Fire os: %s\n", s); fflush(stderr); _Exit(EXIT_FAILURE); }
static uint64_t map_errno(int e) {
    switch (e) {
        case ENOENT: return FIRE_OS_ERR_MISSING;
        case EACCES: case EPERM: case EROFS: return FIRE_OS_ERR_DENIED;
        case EINVAL: case EBADF: case ENAMETOOLONG: case ENOTDIR:
        case EISDIR: case ELOOP: case ESPIPE: case EFAULT: case ERANGE: return FIRE_OS_ERR_INVALID;
        default: return FIRE_OS_ERR_FAILURE;
    }
}
static uint64_t clamp_err(uint64_t err, int allow_missing, int allow_denied) {
    if (err == FIRE_OS_ERR_MISSING && !allow_missing) return FIRE_OS_ERR_FAILURE;
    if (err == FIRE_OS_ERR_DENIED && !allow_denied) return FIRE_OS_ERR_FAILURE;
    return err;
}
static FireBuffer *make_pair(uint64_t v, uint64_t err) {
    FireBuffer *p = calloc(1, sizeof(FireBuffer) + 2 * sizeof(uint64_t));
    if (!p) os_fatal("cannot allocate result pair");
    p->length = 2; p->words[0] = v; p->words[1] = err; return p;
}
static uint64_t path_to_cstr(const FireBytes *path, char stack[4096], char **out) {
    if (!path || (path->len > 0 && !path->ptr) || path->len >= FIRE_OS_MAX_BYTES) return FIRE_OS_ERR_INVALID;
    if (path->len > 0 && memchr(path->ptr, '\0', (size_t)path->len)) return FIRE_OS_ERR_INVALID;
    size_t n = (size_t)path->len; char *dst = (n < 4096) ? stack : malloc(n + 1);
    if (!dst) return FIRE_OS_ERR_FAILURE;
    if (n > 0) memcpy(dst, path->ptr, n);
    dst[n] = '\0'; *out = dst; return FIRE_OS_OK;
}
static void buf_ensure_cap(FireByteBuf *b, uint64_t need) {
    if (need > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf capacity overflow");
    if (need <= b->cap && !b->error) return;
    uint64_t want = (b->error && b->len > need) ? b->len : need, cap = b->cap ? b->cap : 64;
    while (cap < want) cap = (cap <= FIRE_OS_MAX_BYTES / 2) ? cap * 2 : FIRE_OS_MAX_BYTES;
    uint8_t *p = b->error ? malloc((size_t)cap) : realloc(b->data, (size_t)cap);
    if (!p) os_fatal("cannot grow ByteBuf");
    if (b->error) { if (b->len) memcpy(p, b->data, (size_t)b->len); munmap(b->data, (size_t)b->error); b->error = 0; }
    b->data = p; b->cap = cap;
}

static FireByteBuf *buf_assign(FireByteBuf *b, const char *s) {
    uint64_t n = (uint64_t)strlen(s); b->len = 0; buf_ensure_cap(b, n);
    if (n > 0) memcpy(b->data, s, (size_t)n);
    b->len = n; return b;
}

/* Cli */
void fire_os_init_args(int argc, char **argv) { g_argc = (argc > 0 && argv) ? (uint64_t)argc : 0; g_argv = (argc > 0 && argv) ? (const char *const *)argv : NULL; }
uint64_t fire_os_argc(void) { return g_argc; }
const char *fire_os_argv_raw(uint64_t i) { return (i < g_argc && g_argv) ? g_argv[i] : NULL; }
FireByteBuf *fire_os_arg_copy(uint64_t i, FireByteBuf *dst) {
    if (i >= g_argc || !g_argv) os_fatal("argv index out of bounds");
    return buf_assign(dst ? dst : fire_os_buf_alloc(0), g_argv[i] ? g_argv[i] : "");
}
uint64_t fire_os_env(const FireBytes *name, FireByteBuf *dst) {
    char key[256];
    if (!dst || !name || !name->ptr || !name->len || name->len >= sizeof(key) ||
        memchr(name->ptr, '\0', (size_t)name->len) || memchr(name->ptr, '=', (size_t)name->len)) return FIRE_OS_ERR_INVALID;
    memcpy(key, name->ptr, (size_t)name->len); key[name->len] = '\0';
    const char *v = getenv(key); buf_assign(dst, v ? v : "");
    return v ? 0 : FIRE_OS_ERR_MISSING;
}
uint64_t fire_os_host(void) {
#if defined(__linux__)
    return FIRE_HOST_LINUX;
#elif defined(__APPLE__)
    return FIRE_HOST_DARWIN;
#else
    return FIRE_HOST_OTHER;
#endif
}
_Noreturn void fire_os_exit(uint64_t code) { fflush(NULL); exit((int)(code & 0xffU)); }

/* ByteBuf */
typedef struct { FireByteBuf *b[8]; uint32_t n; } BufPool;
static _Thread_local BufPool g_pool;
static FireByteBuf *buf_alloc_fill(uint64_t len, int val) {
    if (len > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf size overflow");
    BufPool *pl = &g_pool;
    if (len <= BULK_CAP && pl->n > 0) {
        FireByteBuf *b = pl->b[--pl->n];
        if (len > b->cap) { uint8_t *p = realloc(b->data, (size_t)len); if (!p) os_fatal("cannot allocate ByteBuf data"); b->data = p; b->cap = len; }
        if (len > 0) memset(b->data, val, (size_t)len);
        b->len = len; b->error = 0; return b;
    }
    FireByteBuf *b = calloc(1, sizeof(FireByteBuf)); if (!b) os_fatal("cannot allocate ByteBuf");
    if (len > 0) { if (!(b->data = val ? malloc((size_t)len) : calloc(1, (size_t)len))) os_fatal("cannot allocate ByteBuf data"); if (val) memset(b->data, val, (size_t)len); b->len = b->cap = len; }
    return b;
}
FireByteBuf *fire_os_buf_alloc(uint64_t len) {
    if (len == 0 && g_pool.n > 0) { FireByteBuf *b = g_pool.b[--g_pool.n]; b->len = 0; b->error = 0; return b; }
    return buf_alloc_fill(len, 0);
}
FireByteBuf *fire_os_buf_fill(uint64_t len, uint64_t v) { return buf_alloc_fill(len, (int)(v & 0xffU)); }
uint64_t fire_os_buf_len(const FireByteBuf *b) { if (!b) os_fatal("null ByteBuf"); return b->len; }
uint64_t fire_os_buf_cap(const FireByteBuf *b) { if (!b) os_fatal("null ByteBuf"); return b->cap; }
FireByteBuf *fire_os_buf_grow(FireByteBuf *b, uint64_t n) {
    if (!b || n > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf grow invalid");
    if (n <= b->len) return b;
    buf_ensure_cap(b, n); memset(b->data + b->len, 0, (size_t)(n - b->len)); b->len = n; return b;
}
FireByteBuf *fire_os_buf_reserve(FireByteBuf *b, uint64_t cap) {
    if (!b || cap > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf reserve invalid");
    if (cap > b->cap || b->error) buf_ensure_cap(b, cap);
    return b;
}
FireByteBuf *fire_os_buf_trunc(FireByteBuf *b, uint64_t n) { if (!b || n > b->len) os_fatal("ByteBuf truncate out of bounds"); b->len = n; return b; }
uint64_t fire_os_buf_free(FireByteBuf *b) {
    if (!b) return 0;
    BufPool *pl = &g_pool;
    if (!b->error && b->cap > 0 && b->cap <= BULK_CAP && pl->n < 8) { pl->b[pl->n++] = b; return 0; }
    if (b->error) munmap(b->data, (size_t)b->error); else free(b->data);
    free(b); return 0;
}
uint64_t fire_os_buf_get(const FireByteBuf *b, uint64_t i) { if (!b || i >= b->len) os_fatal("ByteBuf index out of bounds"); return (uint64_t)b->data[i]; }
FireByteBuf *fire_os_buf_set(FireByteBuf *b, uint64_t i, uint64_t v) { if (!b || i >= b->len) os_fatal("ByteBuf index out of bounds"); b->data[i] = (uint8_t)(v & 0xffU); return b; }
FireByteBuf *fire_os_buf_copy(FireByteBuf *dst, uint64_t d, const FireBytes *src, uint64_t s, uint64_t n) {
    if (!dst || !src || d > dst->len || n > dst->len - d || s > src->len || n > src->len - s ||
        (n > 0 && (!dst->data || !src->ptr))) os_fatal("ByteBuf copy out of bounds");
    if (n > 0) memmove(dst->data + d, src->ptr + s, (size_t)n);
    return dst;
}
FireByteBuf *fire_os_buf_push(FireByteBuf *b, uint64_t byte) {
    if (!b || b->len >= FIRE_OS_MAX_BYTES) os_fatal("ByteBuf push overflow");
    buf_ensure_cap(b, b->len + 1); b->data[b->len++] = (uint8_t)(byte & 0xffU); return b;
}
FireByteBuf *fire_os_buf_push64(FireByteBuf *b, uint64_t val) {
    if (!b || b->len > FIRE_OS_MAX_BYTES - 8) os_fatal("ByteBuf push64 overflow");
    buf_ensure_cap(b, b->len + 8); memcpy(b->data + b->len, &val, 8); b->len += 8; return b;
}
FireByteBuf *fire_os_buf_append(FireByteBuf *b, const FireBytes *src) {
    if (!b || !src || (src->len > 0 && !src->ptr)) os_fatal("ByteBuf append invalid");
    if (src->len == 0) return b;
    if (b->len > FIRE_OS_MAX_BYTES || src->len > FIRE_OS_MAX_BYTES - b->len) os_fatal("ByteBuf size overflow");
    buf_ensure_cap(b, b->len + src->len); memcpy(b->data + b->len, src->ptr, (size_t)src->len); b->len += src->len; return b;
}
static uint8_t *buf_word_ptr(const FireByteBuf *b, uint64_t wi) { if (!b || b->len < 8 || wi > (b->len - 8) / 8) os_fatal("ByteBuf word index out of bounds"); return b->data + wi * 8; }
uint64_t fire_os_buf_get64(const FireByteBuf *b, uint64_t wi) { const uint8_t *p = buf_word_ptr(b, wi); uint64_t v = 0; for (int i = 0; i < 8; ++i) v |= (uint64_t)p[i] << (i * 8); return v; }
FireByteBuf *fire_os_buf_set64(FireByteBuf *b, uint64_t wi, uint64_t val) { uint8_t *p = buf_word_ptr(b, wi); for (int i = 0; i < 8; ++i) p[i] = (uint8_t)(val >> (i * 8)); return b; }

/* Io */
static int translate_flags(uint64_t flags, int *oflags) {
    static const struct { uint64_t f; int p; } map[] = {
        {FIRE_O_CREAT, O_CREAT}, {FIRE_O_EXCL, O_EXCL}, {FIRE_O_TRUNC, O_TRUNC}, {FIRE_O_APPEND, O_APPEND},
        {FIRE_O_DIRECTORY, O_DIRECTORY}, {FIRE_O_NOFOLLOW, O_NOFOLLOW}, {FIRE_O_NONBLOCK, O_NONBLOCK}
    };
    uint64_t acc = flags & FIRE_O_ACCMODE;
    if (flags > 1023ULL || acc == 3ULL) return -1;
    int f = (acc == FIRE_O_RDONLY) ? O_RDONLY : (acc == FIRE_O_WRONLY) ? O_WRONLY : O_RDWR;
    for (size_t i = 0; i < sizeof(map) / sizeof(map[0]); ++i) if (flags & map[i].f) f |= map[i].p;
    *oflags = f | O_CLOEXEC; return 0;
}
static int parse_dirfd(uint64_t dfd, int *out) {
    if (dfd == FIRE_OS_AT_FDCWD) { *out = AT_FDCWD; return 0; }
    return dfd > (uint64_t)INT_MAX ? -1 : (*out = (int)dfd, 0);
}
FireBuffer *fire_os_openat(uint64_t dirfd, const FireBytes *path, uint64_t flags, uint64_t mode) {
    int dfd = 0, oflags = 0, fd;
    if (parse_dirfd(dirfd, &dfd) || translate_flags(flags, &oflags)) return make_pair(0, FIRE_OS_ERR_INVALID);
    char stack[4096], *cpath = NULL; uint64_t perr = path_to_cstr(path, stack, &cpath);
    if (perr) return make_pair(0, perr);
    do { fd = (flags & FIRE_O_CREAT) ? openat(dfd, cpath, oflags, (mode_t)(mode & 07777U)) : openat(dfd, cpath, oflags); } while (fd < 0 && errno == EINTR);
    int saved = errno; if (cpath != stack) free(cpath);
    return (fd < 0) ? make_pair(0, map_errno(saved)) : make_pair((uint64_t)fd, 0);
}
FireBuffer *fire_os_open(const FireBytes *p, uint64_t f, uint64_t m) { return fire_os_openat(FIRE_OS_AT_FDCWD, p, f, m); }
static int dir_owns_fd_locked(int fd) {
    for (uint32_t c = 0; c < DIR_CHUNKS; ++c) {
        DirSlot *ch = g_dir_chunks[c]; if (!ch) continue;
        for (uint32_t i = 0; i < DIR_CHUNK; ++i) if (ch[i].dp && ch[i].fd == fd) return 1;
    }
    return 0;
}
uint64_t fire_os_close(uint64_t fd) {
    if (fd <= 2 || fd > (uint64_t)INT_MAX) return FIRE_OS_ERR_INVALID;
    pthread_mutex_lock(&g_dir_lock);
    if (dir_owns_fd_locked((int)fd)) { pthread_mutex_unlock(&g_dir_lock); return FIRE_OS_ERR_INVALID; }
    int rc = close((int)fd), saved = errno;
    pthread_mutex_unlock(&g_dir_lock);
    return rc ? clamp_err(map_errno(saved), 0, 0) : 0;
}

static FireBuffer *do_io(int kind, uint64_t fd, void *buf, uint64_t len, uint64_t off) {
    if (fd > (uint64_t)INT_MAX || (len > 0 && !buf) || (kind == 1 && off > (uint64_t)INT64_MAX)) return make_pair(0, FIRE_OS_ERR_INVALID);
    uint8_t dummy = 0; void *p = len ? buf : &dummy;
    size_t n = len > (uint64_t)INT_MAX ? (size_t)INT_MAX : (size_t)len; ssize_t rc;
    do { rc = (kind == 0) ? read((int)fd, p, n) : (kind == 1) ? pread((int)fd, p, n, (off_t)off) : write((int)fd, p, n); }
    while (rc < 0 && errno == EINTR);
    int saved = errno;
    return (rc < 0) ? make_pair(0, clamp_err(map_errno(saved), 0, 1)) : make_pair((uint64_t)rc, 0);
}
FireBuffer *fire_os_read(uint64_t fd, const FireMutBytes *d) { return d ? do_io(0, fd, d->ptr, d->len, 0) : make_pair(0, FIRE_OS_ERR_INVALID); }
FireBuffer *fire_os_pread(uint64_t fd, const FireMutBytes *d, uint64_t off) { return d ? do_io(1, fd, d->ptr, d->len, off) : make_pair(0, FIRE_OS_ERR_INVALID); }
FireBuffer *fire_os_write(uint64_t fd, const FireBytes *s) { return s ? do_io(2, fd, (void *)(uintptr_t)s->ptr, s->len, 0) : make_pair(0, FIRE_OS_ERR_INVALID); }

FireBuffer *fire_os_map_file(uint64_t fd) {
    if (fd > (uint64_t)INT_MAX) return make_pair(0, FIRE_OS_ERR_INVALID);
    struct stat st;
    if (fstat((int)fd, &st) != 0) return make_pair(0, clamp_err(map_errno(errno), 0, 1));
    if (!S_ISREG(st.st_mode)) return make_pair(0, FIRE_OS_ERR_INVALID);
    if (st.st_size <= 0) return make_pair((uint64_t)(uintptr_t)fire_os_buf_alloc(0), 0);
    uint64_t sz = (uint64_t)st.st_size;
    if (sz > FIRE_OS_MAX_BYTES || sz > SIZE_MAX) return make_pair(0, FIRE_OS_ERR_INVALID);
    void *m = mmap(NULL, (size_t)sz, PROT_READ | PROT_WRITE, MAP_PRIVATE, (int)fd, 0);
    if (m == MAP_FAILED) return make_pair(0, clamp_err(map_errno(errno), 0, 1));
    FireByteBuf *b = calloc(1, sizeof(FireByteBuf));
    if (!b) { munmap(m, (size_t)sz); return make_pair(0, FIRE_OS_ERR_FAILURE); }
    b->data = (uint8_t *)m; b->len = sz; b->cap = 0; b->error = sz;
    return make_pair((uint64_t)(uintptr_t)b, 0);
}
uint64_t fire_os_getcwd(FireByteBuf *dst) {
    if (!dst) return FIRE_OS_ERR_INVALID;
    char stack[4096], *p = stack; size_t cap = sizeof(stack);
    while (!getcwd(p, cap)) {
        int e = errno;
        if (e != ERANGE || cap >= (1U << 20)) { if (p != stack) free(p); return clamp_err(map_errno(e), 0, 0); }
        cap *= 2; char *np = (p == stack) ? malloc(cap) : realloc(p, cap);
        if (!np) { if (p != stack) free(p); return FIRE_OS_ERR_FAILURE; }
        p = np;
    }
    buf_assign(dst, p); if (p != stack) free(p);
    return 0;
}

static uint64_t mode_to_kind(mode_t m) {
    static const struct { mode_t f; uint64_t k; } t[] = {
        {S_IFREG, FIRE_DT_REG}, {S_IFDIR, FIRE_DT_DIR}, {S_IFLNK, FIRE_DT_LNK},
        {S_IFIFO, FIRE_DT_FIFO}, {S_IFCHR, FIRE_DT_CHR}, {S_IFBLK, FIRE_DT_BLK}, {S_IFSOCK, FIRE_DT_SOCK}
    };
    for (size_t i = 0; i < sizeof(t) / sizeof(t[0]); ++i) if ((m & S_IFMT) == t[i].f) return t[i].k;
    return FIRE_DT_UNKNOWN;
}
static uint64_t finish_stat(int rc, int saved, const struct stat *st, FireStat *out) {
    if (rc != 0) return map_errno(saved);
    out->dev = (uint64_t)st->st_dev; out->ino = (uint64_t)st->st_ino;
    out->mode = (uint64_t)st->st_mode; out->nlink = (uint64_t)st->st_nlink;
    out->size = st->st_size >= 0 ? (uint64_t)st->st_size : 0;
    out->blocks = st->st_blocks >= 0 ? (uint64_t)st->st_blocks : 0;
#ifdef __APPLE__
    out->mtime_sec = (uint64_t)st->st_mtimespec.tv_sec;
#else
    out->mtime_sec = (uint64_t)st->st_mtim.tv_sec;
#endif
    out->kind = mode_to_kind(st->st_mode); return 0;
}
uint64_t fire_os_fstat(uint64_t fd, FireStat *out) {
    if (!out) return FIRE_OS_ERR_INVALID;
    memset(out, 0, sizeof(*out)); if (fd > (uint64_t)INT_MAX) return FIRE_OS_ERR_INVALID;
    struct stat st; int rc = fstat((int)fd, &st), saved = errno;
    return rc != 0 ? clamp_err(map_errno(saved), 0, 0) : finish_stat(0, 0, &st, out);
}
uint64_t fire_os_fstatat(uint64_t dirfd, const FireBytes *path, FireStat *out, uint64_t flags) {
    if (!out) return FIRE_OS_ERR_INVALID;
    memset(out, 0, sizeof(*out)); int dfd = 0;
    if (parse_dirfd(dirfd, &dfd) || (flags & ~(uint64_t)FIRE_AT_SYMLINK_NOFOLLOW)) return FIRE_OS_ERR_INVALID;
    char stack[4096], *cpath = NULL; uint64_t perr = path_to_cstr(path, stack, &cpath);
    if (perr) return perr;
    struct stat st; int rc = fstatat(dfd, cpath, &st, (flags & FIRE_AT_SYMLINK_NOFOLLOW) ? AT_SYMLINK_NOFOLLOW : 0), saved = errno;
    if (cpath != stack) free(cpath);
    return finish_stat(rc, saved, &st, out);
}
uint64_t fire_os_lstat(const FireBytes *p, FireStat *out) { return fire_os_fstatat(FIRE_OS_AT_FDCWD, p, out, FIRE_AT_SYMLINK_NOFOLLOW); }
uint64_t fire_os_isatty(uint64_t fd) { return (fd <= (uint64_t)INT_MAX && isatty((int)fd) == 1) ? 1ULL : 0ULL; }

/* Dir */
static DirSlot *dir_alloc_chunk(uint32_t c) {
    DirSlot *ch = calloc(DIR_CHUNK, sizeof(DirSlot));
    if (!ch) return NULL;
    for (uint32_t i = 0; i < DIR_CHUNK; ++i) { pthread_mutex_init(&ch[i].lock, NULL); ch[i].fd = -1; ch[i].gen = 1; }
    return (g_dir_chunks[c] = ch);
}
static FireBuffer *dir_wrap_locked(DIR *dp, int saved, int allow_missing, int allow_denied) {
    if (!dp) { pthread_mutex_unlock(&g_dir_lock); return make_pair(0, clamp_err(map_errno(saved), allow_missing, allow_denied)); }
    for (uint32_t c = 0; c < DIR_CHUNKS; ++c) {
        DirSlot *ch = g_dir_chunks[c] ? g_dir_chunks[c] : dir_alloc_chunk(c);
        if (!ch) break;
        for (uint32_t i = 0; i < DIR_CHUNK; ++i) if (!ch[i].dp) {
            ch[i].dp = dp; ch[i].fd = dirfd(dp);
            uint64_t h = ((uint64_t)ch[i].gen << 16) | (uint64_t)(c * DIR_CHUNK + i);
            pthread_mutex_unlock(&g_dir_lock); return make_pair(h, 0);
        }
    }
    pthread_mutex_unlock(&g_dir_lock); closedir(dp);
    return make_pair(0, FIRE_OS_ERR_FAILURE);
}
static DirSlot *dir_acquire(uint64_t h, int release) {
    uint32_t idx = (uint32_t)(h & 0xffffU), gen = (uint32_t)((h >> 16) & 0xffffffffU);
    if ((h >> 48) != 0 || !gen || idx >= DIR_MAX) return NULL;
    pthread_mutex_lock(&g_dir_lock);
    DirSlot *ch = g_dir_chunks[idx / DIR_CHUNK], *s = ch ? &ch[idx % DIR_CHUNK] : NULL;
    if (!s) { pthread_mutex_unlock(&g_dir_lock); return NULL; }
    pthread_mutex_lock(&s->lock);
    if (!s->dp || s->gen != gen) { pthread_mutex_unlock(&s->lock); pthread_mutex_unlock(&g_dir_lock); return NULL; }
    if (!release) pthread_mutex_unlock(&g_dir_lock);
    return s;
}
FireBuffer *fire_os_opendir(const FireBytes *path) {
    char stack[4096], *cpath = NULL; uint64_t perr = path_to_cstr(path, stack, &cpath);
    if (perr) return make_pair(0, perr);
    DIR *dp = opendir(cpath); int saved = errno;
    if (cpath != stack) free(cpath);
    pthread_mutex_lock(&g_dir_lock);
    return dir_wrap_locked(dp, saved, 1, 1);
}
FireBuffer *fire_os_fdopendir(uint64_t fd) {
    if (fd <= 2 || fd > (uint64_t)INT_MAX) return make_pair(0, FIRE_OS_ERR_INVALID);
    pthread_mutex_lock(&g_dir_lock);
    if (dir_owns_fd_locked((int)fd)) { pthread_mutex_unlock(&g_dir_lock); return make_pair(0, FIRE_OS_ERR_INVALID); }
    DIR *dp = fdopendir((int)fd); int saved = errno;
    return dir_wrap_locked(dp, saved, 0, 0);
}
FireBuffer *fire_os_dirfd(uint64_t h) {
    DirSlot *s = dir_acquire(h, 0);
    if (!s) return make_pair(0, FIRE_OS_ERR_INVALID);
    int fd = dirfd(s->dp); pthread_mutex_unlock(&s->lock);
    return (fd < 0) ? make_pair(0, FIRE_OS_ERR_INVALID) : make_pair((uint64_t)fd, 0);
}
FireBuffer *fire_os_readdir(uint64_t h, FireByteBuf *out) {
    if (!out) return make_pair(0, FIRE_OS_ERR_INVALID);
    out->len = 0; DirSlot *s = dir_acquire(h, 0);
    if (!s) return make_pair(0, FIRE_OS_ERR_INVALID);
    errno = 0; struct dirent *de = readdir(s->dp); int saved = errno;
    if (!de) { pthread_mutex_unlock(&s->lock); return saved ? make_pair(0, clamp_err(map_errno(saved), 0, 0)) : make_pair(0, 0); }
    uint64_t n = (uint64_t)strlen(de->d_name), tag = 1ULL + (uint64_t)(unsigned char)de->d_type;
    if (n > FIRE_OS_MAX_BYTES) { pthread_mutex_unlock(&s->lock); return make_pair(0, FIRE_OS_ERR_FAILURE); }
    buf_ensure_cap(out, n); if (n > 0) memcpy(out->data, de->d_name, (size_t)n);
    out->len = n; pthread_mutex_unlock(&s->lock); return make_pair(tag, 0);
}
static void pack_bulk(FireByteBuf *dst, const uint64_t hdr[8], const char *name) {
    uint64_t n = hdr[7], pad = (n + 7ULL) & ~7ULL, rec = 64ULL + pad;
    if (dst->len > FIRE_OS_MAX_BYTES || rec > FIRE_OS_MAX_BYTES - dst->len) os_fatal("dir_readbulk overflow");
    buf_ensure_cap(dst, dst->len + rec); uint8_t *p = dst->data + dst->len;
    memcpy(p, hdr, 64); if (n > 0) memcpy(p + 64, name, (size_t)n);
    if (pad > n) memset(p + 64 + n, 0, (size_t)(pad - n));
    dst->len += rec;
}
static int pack_stat_rec(FireByteBuf *dst, int dfd, const char *name, uint64_t nlen) {
    struct stat st;
    if (fstatat(dfd, name, &st, AT_SYMLINK_NOFOLLOW) != 0) return 0;
    uint64_t hdr[8] = {mode_to_kind(st.st_mode), (uint64_t)st.st_mode, (uint64_t)st.st_nlink, (uint64_t)st.st_dev,
        (uint64_t)st.st_ino, st.st_size >= 0 ? (uint64_t)st.st_size : 0, st.st_blocks >= 0 ? (uint64_t)st.st_blocks : 0, nlen};
    pack_bulk(dst, hdr, name); return 1;
}
#ifdef __APPLE__
static int bulk_take(const char **p, const char *eend, int on, void *dst, size_t sz) {
    if (!on || (size_t)(eend - *p) < sz) return 0;
    memcpy(dst, *p, sz); *p += sz; return 1;
}
static uint64_t readbulk_apple(int dfd, FireByteBuf *dst, uint64_t *err) {
    char *raw = malloc(BULK_CAP); if (!raw) { *err = FIRE_OS_ERR_FAILURE; return 0; }
    struct attrlist al = {.bitmapcount = ATTR_BIT_MAP_COUNT, .commonattr = ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_NAME | ATTR_CMN_DEVID |
        ATTR_CMN_OBJTYPE | ATTR_CMN_ACCESSMASK | ATTR_CMN_FILEID, .dirattr = ATTR_DIR_LINKCOUNT | ATTR_DIR_ALLOCSIZE,
        .fileattr = ATTR_FILE_LINKCOUNT | ATTR_FILE_TOTALSIZE | ATTR_FILE_ALLOCSIZE};
    int nent; uint64_t count = 0;
    while (!count && !*err && (nent = getattrlistbulk(dfd, &al, raw, BULK_CAP, 0)) != 0) {
        if (nent < 0) { *err = clamp_err(map_errno(errno), 0, 0); break; }
        const char *cur = raw, *end = raw + BULK_CAP;
        for (int i = 0; i < nent && (size_t)(end - cur) >= 4; ++i) {
            uint32_t elen = 0; memcpy(&elen, cur, 4);
            if (elen < 24 || elen > (size_t)(end - cur)) { *err = FIRE_OS_ERR_FAILURE; break; }
            const char *eend = cur + elen, *p = cur + 4, *name = NULL;
            attribute_set_t r; memcpy(&r, p, sizeof(r)); p += sizeof(r);
            attrreference_t nr = {0}; dev_t dev = 0; uint32_t obj = 0, acc = 0, dl = 0, fl = 0;
            uint64_t ino = 0, nlen = 0; off_t da = 0, fsz = 0, fa = 0;
            if (bulk_take(&p, eend, (r.commonattr & ATTR_CMN_NAME) != 0, &nr, 8)) {
                size_t base_off = (size_t)((p - 8) - cur);
                if (nr.attr_dataoffset >= 0 ? (size_t)nr.attr_dataoffset <= (size_t)elen - base_off
                                            : (size_t)(-nr.attr_dataoffset) <= base_off) {
                    const char *np = (p - 8) + nr.attr_dataoffset;
                    if (nr.attr_length > 0 && nr.attr_length <= (size_t)(eend - np) &&
                        !np[nr.attr_length - 1] && !memchr(np, '\0', nr.attr_length - 1))
                        { name = np; nlen = nr.attr_length - 1; }
                }
            }
            bulk_take(&p, eend, (r.commonattr & ATTR_CMN_DEVID) != 0, &dev, 4);
            bulk_take(&p, eend, (r.commonattr & ATTR_CMN_OBJTYPE) != 0, &obj, 4);
            bulk_take(&p, eend, (r.commonattr & ATTR_CMN_ACCESSMASK) != 0, &acc, 4);
            bulk_take(&p, eend, (r.commonattr & ATTR_CMN_FILEID) != 0, &ino, 8);
            bulk_take(&p, eend, (r.dirattr & ATTR_DIR_LINKCOUNT) != 0, &dl, 4);
            bulk_take(&p, eend, (r.dirattr & ATTR_DIR_ALLOCSIZE) != 0, &da, 8);
            bulk_take(&p, eend, (r.fileattr & ATTR_FILE_LINKCOUNT) != 0, &fl, 4);
            bulk_take(&p, eend, (r.fileattr & ATTR_FILE_TOTALSIZE) != 0, &fsz, 8);
            bulk_take(&p, eend, (r.fileattr & ATTR_FILE_ALLOCSIZE) != 0, &fa, 8);
            cur = eend; if (!name) continue;
            uint32_t nc = ATTR_CMN_DEVID | ATTR_CMN_OBJTYPE | ATTR_CMN_ACCESSMASK | ATTR_CMN_FILEID;
            uint32_t nf = ATTR_FILE_LINKCOUNT | ATTR_FILE_TOTALSIZE | ATTR_FILE_ALLOCSIZE;
            if ((obj == FIRE_VREG || obj == FIRE_VLNK) && (r.commonattr & nc) == nc && (r.fileattr & nf) == nf) {
                uint64_t hdr[8] = {obj == FIRE_VREG ? FIRE_DT_REG : FIRE_DT_LNK, (obj == FIRE_VREG ? S_IFREG : S_IFLNK) | (uint64_t)(acc & 07777U), fl, (uint64_t)dev, ino, fsz > 0 ? (uint64_t)fsz : 0, fa > 0 ? (uint64_t)fa / 512ULL : 0, nlen};
                pack_bulk(dst, hdr, name); ++count;
            } else if (pack_stat_rec(dst, dfd, name, nlen)) ++count;
        }
    }
    free(raw); return count;
}
#endif
FireBuffer *fire_os_dir_readbulk(uint64_t h, FireByteBuf *dst) {
    if (!dst) return make_pair(0, FIRE_OS_ERR_INVALID);
    dst->len = 0; DirSlot *s = dir_acquire(h, 0);
    if (!s) return make_pair(0, FIRE_OS_ERR_INVALID);
    int dfd = dirfd(s->dp);
    if (dfd < 0) { int e = errno; pthread_mutex_unlock(&s->lock); return make_pair(0, clamp_err(map_errno(e), 0, 0)); }
    uint64_t count = 0, err = 0;
#ifdef __APPLE__
    count = readbulk_apple(dfd, dst, &err);
#else
    while (count == 0 || dst->len < BULK_CAP) {
        errno = 0; struct dirent *de = readdir(s->dp);
        if (!de) { if (errno) err = clamp_err(map_errno(errno), 0, 0); break; }
        if (pack_stat_rec(dst, dfd, de->d_name, (uint64_t)strlen(de->d_name))) ++count;
    }
#endif
    pthread_mutex_unlock(&s->lock);
    return err ? make_pair(0, err) : make_pair(count, 0);
}
uint64_t fire_os_closedir(uint64_t h) {
    DirSlot *s = dir_acquire(h, 1);
    if (!s) return FIRE_OS_ERR_INVALID;
    DIR *dp = s->dp; s->dp = NULL; s->fd = -1;
    if (++s->gen == 0) s->gen = 1;
    pthread_mutex_unlock(&s->lock);
    int rc = closedir(dp), saved = errno;
    pthread_mutex_unlock(&g_dir_lock);
    return rc == 0 ? 0 : clamp_err(map_errno(saved), 0, 0);
}
