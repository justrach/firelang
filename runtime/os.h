#ifndef FIRE_OS_H
#define FIRE_OS_H

#include <stddef.h>
#include <stdint.h>
#include "heap.h"

_Static_assert(sizeof(size_t) >= 8, "Fire requires a 64-bit target");

/* Matches bootstrap/slice.fire upper bound (2^44 bytes). */
#define FIRE_OS_MAX_BYTES UINT64_C(17592186044416)

/* Portable sentinel translated to platform AT_FDCWD (-2 on macOS, -100 on Linux). */
#define FIRE_OS_AT_FDCWD UINT64_MAX

/* Error IDs matching bootstrap/errors.fire (1..4 Disk.*, 5..8 Files.*, 9..12 Io.*). */
enum {
    FIRE_OS_OK          = 0,
    FIRE_OS_ERR_MISSING = 9,   /* Io.Missing */
    FIRE_OS_ERR_DENIED  = 10,  /* Io.Denied  */
    FIRE_OS_ERR_INVALID = 11,  /* Io.Invalid */
    FIRE_OS_ERR_FAILURE = 12   /* Io.Failure */
};

/* Portable open/openat flags translated to host O_* flags. */
enum {
    FIRE_O_RDONLY    = 0u,
    FIRE_O_WRONLY    = 1u,
    FIRE_O_RDWR      = 2u,
    FIRE_O_ACCMODE   = 3u,
    FIRE_O_CREAT     = 1u << 2,
    FIRE_O_EXCL      = 1u << 3,
    FIRE_O_TRUNC     = 1u << 4,
    FIRE_O_APPEND    = 1u << 5,
    FIRE_O_DIRECTORY = 1u << 6,
    FIRE_O_NOFOLLOW  = 1u << 7,
    FIRE_O_NONBLOCK  = 1u << 8,
    FIRE_O_CLOEXEC   = 1u << 9
};

/* Portable fstatat flags. */
enum {
    FIRE_AT_SYMLINK_NOFOLLOW = 1u
};

/* What fire_os_faccessat asks for, as in one digit of a mode. */
enum {
    FIRE_ACCESS_EXECUTE = 1u,
    FIRE_ACCESS_WRITE   = 2u,
    FIRE_ACCESS_READ    = 4u
};

/* Portable dirent / stat kind values matching POSIX DT_* across macOS & Linux. */
enum {
    FIRE_DT_UNKNOWN = 0,
    FIRE_DT_FIFO    = 1,
    FIRE_DT_CHR     = 2,
    FIRE_DT_DIR     = 4,
    FIRE_DT_BLK     = 6,
    FIRE_DT_REG     = 8,
    FIRE_DT_LNK     = 10,
    FIRE_DT_SOCK    = 12,
    FIRE_DT_WHT     = 14
};

#ifndef FIRE_BYTES_DEFINED
#define FIRE_BYTES_DEFINED
typedef struct FireBytes {
    const uint8_t *ptr;
    uint64_t len;
} FireBytes;

typedef struct FireMutBytes {
    uint8_t *ptr;
    uint64_t len;
} FireMutBytes;
#endif

/* Owned growable byte buffer. Leading (data, len) layout matches FireBytes/FireMutBytes. */
typedef struct FireByteBuf {
    uint8_t *data;
    uint64_t len;
    uint64_t cap;
    uint64_t error;
} FireByteBuf;

/* The stack record made by statNew. Preserve the field order in bootstrap/bytebuf.fire. */
typedef struct FireStat {
    uint64_t dev;
    uint64_t ino;
    uint64_t mode;
    uint64_t nlink;
    uint64_t size;
    uint64_t blocks;
    uint64_t mtime_sec;
    uint64_t kind;
    uint64_t owner; /* the user in the low half, the group in the high half */
    uint64_t atime_sec, ctime_sec;
    uint64_t atime_nsec, mtime_nsec, ctime_nsec;
} FireStat;
_Static_assert(sizeof(FireStat) == 112, "Stat layout must match bootstrap/frame.fire");

/* Cli */
void fire_os_init_args(int argc, char **argv);
uint64_t fire_os_argc(void);
const char *fire_os_argv_raw(uint64_t index);
FireByteBuf *fire_os_arg_copy(uint64_t index, FireByteBuf *dst);
uint64_t fire_os_environ(FireByteBuf *dst);
_Noreturn void fire_os_exit(uint64_t code);
_Noreturn void fire_os_stop(const FireBytes *m);

/* ByteBuf. Compiled programs read and write the length, the bytes and the words themselves. */
FireByteBuf *fire_os_buf_alloc(uint64_t len);
FireByteBuf *fire_os_buf_fill(uint64_t len, uint64_t byte_val);
FireByteBuf *fire_os_buf_grow(FireByteBuf *buf, uint64_t new_len);
FireByteBuf *fire_os_buf_reserve(FireByteBuf *buf, uint64_t min_cap);
uint64_t fire_os_buf_free(FireByteBuf *buf);
FireByteBuf *fire_os_buf_copy(FireByteBuf *dst, uint64_t dst_off,
                              const FireBytes *src, uint64_t src_off, uint64_t n);
FireByteBuf *fire_os_buf_push(FireByteBuf *b, uint64_t byte);
FireByteBuf *fire_os_buf_push64(FireByteBuf *b, uint64_t val);
FireByteBuf *fire_os_buf_append(FireByteBuf *b, const FireBytes *src);

/* Io (pair-returning ops yield FireBuffer[2] = { value, error }; status ops yield 0 or error) */
FireBuffer *fire_os_open(const FireBytes *path, uint64_t flags, uint64_t mode);
FireBuffer *fire_os_openat(uint64_t dirfd, const FireBytes *path, uint64_t flags, uint64_t mode);
uint64_t fire_os_close(uint64_t fd);
FireBuffer *fire_os_read(uint64_t fd, const FireMutBytes *dst);
FireBuffer *fire_os_pread(uint64_t fd, const FireMutBytes *dst, uint64_t offset);
FireBuffer *fire_os_write(uint64_t fd, const FireBytes *src);
/* Sets the offset for the next read or write, counted from the start (0), from where it is (1) or from the end (2), and gives it. */
FireBuffer *fire_os_seek(uint64_t fd, uint64_t offset, uint64_t from);
FireBuffer *fire_os_map_file(uint64_t fd);
uint64_t fire_os_getcwd(FireByteBuf *dst);
uint64_t fire_os_realpath(const FireBytes *path, FireByteBuf *dst);
uint64_t fire_os_chdir(const FireBytes *path);
/* The number the system has for the last error in this thread. */
uint64_t fire_os_errno(void);
/* From here on a write to a pipe that nobody reads is an error and not the end of the process. */
uint64_t fire_os_ignore_sigpipe(void);
uint64_t fire_os_fstat(uint64_t fd, FireStat *out);
uint64_t fire_os_lstat(const FireBytes *path, FireStat *out);
uint64_t fire_os_fstatat(uint64_t dirfd, const FireBytes *path, FireStat *out, uint64_t flags);
/* 0 if the effective user may do all that `access` asks for with what path leads to, links followed. */
uint64_t fire_os_faccessat(uint64_t dirfd, const FireBytes *path, uint64_t access);
uint64_t fire_os_isatty(uint64_t fd);
uint64_t fire_os_cpus(void);
/* Clock.ns, monotonic nanoseconds with an arbitrary epoch. Zero on failure. */
uint64_t fire_os_clock_ns(void);
uint64_t fire_os_now(void); /* seconds since the epoch, */
uint64_t fire_os_now_us(void); /* and microseconds */

/* Dir */
FireBuffer *fire_os_opendir(const FireBytes *path);
FireBuffer *fire_os_fdopendir(uint64_t fd);
FireBuffer *fire_os_dirfd(uint64_t dir_handle);
FireBuffer *fire_os_readdir(uint64_t dir_handle, FireByteBuf *name_out);
FireBuffer *fire_os_dir_readbulk(uint64_t fd, FireByteBuf *dst);
FireBuffer *fire_os_dir_readnames(uint64_t fd, FireByteBuf *dst);
uint64_t fire_os_closedir(uint64_t dir_handle);

/* Proc. A command is the text up to the first NUL, which cmd has to hold, and /bin/sh runs it. A status is
   that of waitpid. The low half of a handle is the descriptor of the pipe, for fire_os_read. */
FireBuffer *fire_os_popen(const FireBytes *cmd, uint64_t write);
FireBuffer *fire_os_pclose(uint64_t pipe_handle);
FireBuffer *fire_os_pipe_write(uint64_t pipe_handle, const FireBytes *src);
FireBuffer *fire_os_system(const FireBytes *cmd);
/* Runs a program without a shell and waits for it. argv has its name, looked for in PATH if there is no slash in it, and its
   arguments, each with its NUL. With `capture` 0 it has the input and output of this process. With 1 its input is empty and what
   it writes is added to out and err, until nobody can write more. */
FireBuffer *fire_os_run(const FireBytes *argv, uint64_t capture, FireByteBuf *out, FireByteBuf *err);

/* Both OS shims implement the same buffer and argument ABI. Other translation
   units only see the declarations above. Count this section in the runtime audit. */
#ifdef FIRE_OS_IMPLEMENTATION
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _MSC_VER
#define FIRE_TLS __declspec(thread)
#else
#define FIRE_TLS _Thread_local
#endif

static uint64_t g_argc;
static const char *const *g_argv;
static _Noreturn void os_fatal(const char *s) { fprintf(stderr, "Fire os: %s\n", s); fflush(stderr); _Exit(EXIT_FAILURE); }
/* Generated code reads both words right after the call and never frees the pair. */
static FireBuffer *make_pair(uint64_t v, uint64_t err) {
    static FIRE_TLS uint64_t pair[4] = {2, 0, 0, 0};
    pair[2] = v; pair[3] = err; return (FireBuffer *)pair;
}
static FireBuffer *invalid(void) { return make_pair(0, FIRE_OS_ERR_INVALID); }

uint64_t fire_os_argc(void) { return g_argc; }
const char *fire_os_argv_raw(uint64_t i) { return (i < g_argc && g_argv) ? g_argv[i] : NULL; }
FireByteBuf *fire_os_arg_copy(uint64_t i, FireByteBuf *dst) {
    if (i >= g_argc || !g_argv) os_fatal("argv index out of bounds");
    const char *s = g_argv[i] ? g_argv[i] : ""; FireByteBuf *out = dst ? dst : fire_os_buf_alloc(0);
    out->len = 0; return fire_os_buf_append(out, &(FireBytes){(const uint8_t *)s, strlen(s)});
}
_Noreturn void fire_os_stop(const FireBytes *m) {
    fflush(NULL); fputs("Fire: check failed in ", stderr); fwrite(m->ptr, 1, (size_t)m->len, stderr); fputc('\n', stderr); fflush(stderr); _Exit(EXIT_FAILURE);
}

/* Each platform supplies thread storage, file mappings and initial data allocation. */
enum { BUF_REUSE_LIMIT = 65536 };
typedef struct BufPool { FireByteBuf *b[8]; uint32_t n; struct BufPool *next; } BufPool;
static inline BufPool *pool(void);
static void buf_unmap(FireByteBuf *b);
static void buf_fill_data(FireByteBuf *b, uint64_t len, int byte);
#if defined(MREMAP_MAYMOVE) && !defined(_WIN32)
static void buf_remap(FireByteBuf *b, uint64_t cap);
#endif

/* File views have no capacity. Copy the entire live prefix before releasing
   one, even if the requested capacity is smaller than the current length. */
static void buf_ensure_cap(FireByteBuf *b, uint64_t need) {
    if (need > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf capacity overflow");
    if (need <= b->cap) return;
    if (b->error && b->len > need) need = b->len;
    uint64_t cap = b->cap ? b->cap : 64;
    while (cap < need) cap = cap <= FIRE_OS_MAX_BYTES / 2 ? cap * 2 : FIRE_OS_MAX_BYTES;
#if defined(MREMAP_MAYMOVE) && !defined(_WIN32)
    if (b->error && b->cap) { buf_remap(b, cap); return; }
#endif
    uint8_t *p = b->error ? malloc((size_t)cap) : realloc(b->data, (size_t)cap);
    if (!p) os_fatal("cannot grow ByteBuf");
    if (b->error) {
        if (b->len) memcpy(p, b->data, (size_t)b->len);
        buf_unmap(b);
        b->error = 0;
    }
    b->data = p; b->cap = cap;
}

FireByteBuf *fire_os_buf_fill(uint64_t len, uint64_t v) {
    if (len > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf size overflow");
    BufPool *pl = pool();
    FireByteBuf *b = len <= BUF_REUSE_LIMIT && pl->n ? pl->b[--pl->n] : calloc(1, sizeof(*b));
    if (!b) os_fatal("cannot allocate ByteBuf");
    b->len = b->error = 0;
    if (len) buf_fill_data(b, len, (int)(v & 0xffU));
    b->len = len;
    return b;
}
FireByteBuf *fire_os_buf_alloc(uint64_t len) { return fire_os_buf_fill(len, 0); }
FireByteBuf *fire_os_buf_grow(FireByteBuf *b, uint64_t n) {
    if (!b || n > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf grow invalid");
    if (n <= b->len) return b;
    buf_ensure_cap(b, n); memset(b->data + b->len, 0, (size_t)(n - b->len)); b->len = n; return b;
}
FireByteBuf *fire_os_buf_reserve(FireByteBuf *b, uint64_t cap) {
    if (!b || cap > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf reserve invalid");
    if (cap > b->cap) buf_ensure_cap(b, cap);
    return b;
}
uint64_t fire_os_buf_free(FireByteBuf *b) {
    if (!b) return 0;
    BufPool *pl = pool();
    if (!b->error && b->cap > 0 && b->cap <= POOL_CAP && pl->n < 8) { pl->b[pl->n++] = b; return 0; }
    if (b->error) buf_unmap(b); else free(b->data);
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
    buf_ensure_cap(b, b->len + src->len); memcpy(b->data + b->len, src->ptr, (size_t)src->len);
    b->len += src->len; return b;
}
/* These two are only called when there is no room. */
FireByteBuf *fire_os_buf_push(FireByteBuf *b, uint64_t byte) { return fire_os_buf_append(b, &(FireBytes){&(uint8_t){(uint8_t)byte}, 1}); }
FireByteBuf *fire_os_buf_push64(FireByteBuf *b, uint64_t val) { return fire_os_buf_append(b, &(FireBytes){(const uint8_t *)&val, 8}); }
#endif /* FIRE_OS_IMPLEMENTATION */

#endif
