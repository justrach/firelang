/* Thin Windows ByteBuf + stdout write + Cli. Other Io/Dir calls return Failure. */
#ifdef _WIN32
#include "os.h"
#include "heap.h"
#include <errno.h>
#include <io.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint64_t g_argc;
static const char *const *g_argv;
static _Noreturn void os_fatal(const char *s) { fprintf(stderr, "Fire os: %s\n", s); exit(EXIT_FAILURE); }

static FireBuffer *make_pair(uint64_t v, uint64_t err) {
    FireBuffer *p = calloc(1, sizeof(FireBuffer) + 2 * sizeof(uint64_t));
    if (!p) os_fatal("cannot allocate result pair");
    p->length = 2; p->words[0] = v; p->words[1] = err; return p;
}

static void buf_ensure_cap(FireByteBuf *b, uint64_t need) {
    if (need > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf capacity overflow");
    if (need <= b->cap) return;
    uint64_t cap = b->cap ? b->cap : 64;
    while (cap < need) cap = (cap <= FIRE_OS_MAX_BYTES / 2) ? cap * 2 : FIRE_OS_MAX_BYTES;
    uint8_t *p = realloc(b->data, (size_t)cap);
    if (!p) os_fatal("cannot grow ByteBuf");
    b->data = p; b->cap = cap;
}

void fire_os_init_args(int argc, char **argv) {
    g_argc = (argc > 0 && argv) ? (uint64_t)argc : 0;
    g_argv = (argc > 0 && argv) ? (const char *const *)argv : NULL;
}
uint64_t fire_os_argc(void) { return g_argc; }
const char *fire_os_argv_raw(uint64_t i) { return (i < g_argc && g_argv) ? g_argv[i] : NULL; }
FireByteBuf *fire_os_arg_copy(uint64_t i, FireByteBuf *dst) {
    if (i >= g_argc || !g_argv) os_fatal("argv index out of bounds");
    const char *s = g_argv[i] ? g_argv[i] : ""; uint64_t n = (uint64_t)strlen(s);
    if (n > FIRE_OS_MAX_BYTES) os_fatal("argv string too long");
    FireByteBuf *out = dst ? dst : fire_os_buf_alloc(n);
    if (dst) { out->len = 0; buf_ensure_cap(out, n); }
    if (n > 0) memcpy(out->data, s, (size_t)n);
    out->len = n; out->error = 0; return out;
}
_Noreturn void fire_os_exit(uint64_t code) { fflush(NULL); exit((int)(code & 0xffU)); }

FireByteBuf *fire_os_buf_alloc(uint64_t len) {
    if (len > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf size overflow");
    FireByteBuf *b = calloc(1, sizeof(FireByteBuf));
    if (!b) os_fatal("cannot allocate ByteBuf");
    if (len > 0) { if (!(b->data = calloc(1, (size_t)len))) os_fatal("cannot allocate ByteBuf data"); b->len = b->cap = len; }
    return b;
}
uint64_t fire_os_buf_len(const FireByteBuf *b) { if (!b) os_fatal("null ByteBuf"); return b->len; }
uint64_t fire_os_buf_cap(const FireByteBuf *b) { if (!b) os_fatal("null ByteBuf"); return b->cap; }
FireByteBuf *fire_os_buf_grow(FireByteBuf *b, uint64_t n) {
    if (!b || n > FIRE_OS_MAX_BYTES) os_fatal("ByteBuf grow invalid");
    if (n <= b->len) return b;
    buf_ensure_cap(b, n); memset(b->data + b->len, 0, (size_t)(n - b->len)); b->len = n; return b;
}
FireByteBuf *fire_os_buf_trunc(FireByteBuf *b, uint64_t n) {
    if (!b || n > b->len) os_fatal("ByteBuf truncate out of bounds"); b->len = n; return b;
}
uint64_t fire_os_buf_free(FireByteBuf *b) { if (b) { free(b->data); free(b); } return 0; }
uint64_t fire_os_buf_get(const FireByteBuf *b, uint64_t i) {
    if (!b || i >= b->len) os_fatal("ByteBuf index out of bounds"); return (uint64_t)b->data[i];
}
FireByteBuf *fire_os_buf_set(FireByteBuf *b, uint64_t i, uint64_t v) {
    if (!b || i >= b->len) os_fatal("ByteBuf index out of bounds"); b->data[i] = (uint8_t)(v & 0xffU); return b;
}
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
FireByteBuf *fire_os_buf_append(FireByteBuf *b, const FireBytes *src) {
    if (!b || !src || (src->len > 0 && !src->ptr)) os_fatal("ByteBuf append invalid");
    if (src->len == 0) return b;
    if (b->len > FIRE_OS_MAX_BYTES || src->len > FIRE_OS_MAX_BYTES - b->len) os_fatal("ByteBuf size overflow");
    buf_ensure_cap(b, b->len + src->len); memcpy(b->data + b->len, src->ptr, (size_t)src->len);
    b->len += src->len; return b;
}
static uint8_t *buf_word_ptr(const FireByteBuf *b, uint64_t wi) {
    if (!b || b->len < 8 || wi > (b->len - 8) / 8) os_fatal("ByteBuf word index out of bounds");
    return b->data + wi * 8;
}
uint64_t fire_os_buf_get64(const FireByteBuf *b, uint64_t wi) {
    const uint8_t *p = buf_word_ptr(b, wi); uint64_t v = 0;
    for (int i = 0; i < 8; ++i) v |= (uint64_t)p[i] << (i * 8);
    return v;
}
FireByteBuf *fire_os_buf_set64(FireByteBuf *b, uint64_t wi, uint64_t val) {
    uint8_t *p = buf_word_ptr(b, wi);
    for (int i = 0; i < 8; ++i) p[i] = (uint8_t)(val >> (i * 8));
    return b;
}

FireBuffer *fire_os_write(uint64_t fd, const FireBytes *s) {
    if (!s || fd > (uint64_t)INT_MAX || (s->len > 0 && !s->ptr)) return make_pair(0, FIRE_OS_ERR_INVALID);
    if (s->len == 0) return make_pair(0, 0);
    unsigned n = s->len > (uint64_t)INT_MAX ? (unsigned)INT_MAX : (unsigned)s->len;
    int rc = _write((int)fd, s->ptr, n);
    return rc < 0 ? make_pair(0, FIRE_OS_ERR_FAILURE) : make_pair((uint64_t)(unsigned)rc, 0);
}

static FireBuffer *fail_pair(void) { return make_pair(0, FIRE_OS_ERR_FAILURE); }
FireBuffer *fire_os_open(const FireBytes *p, uint64_t f, uint64_t m) { (void)p; (void)f; (void)m; return fail_pair(); }
FireBuffer *fire_os_openat(uint64_t d, const FireBytes *p, uint64_t f, uint64_t m) { (void)d; (void)p; (void)f; (void)m; return fail_pair(); }
uint64_t fire_os_close(uint64_t fd) { (void)fd; return FIRE_OS_ERR_FAILURE; }
FireBuffer *fire_os_read(uint64_t fd, const FireMutBytes *d) { (void)fd; (void)d; return fail_pair(); }
FireBuffer *fire_os_pread(uint64_t fd, const FireMutBytes *d, uint64_t off) { (void)fd; (void)d; (void)off; return fail_pair(); }
FireBuffer *fire_os_map_file(uint64_t fd) { (void)fd; return fail_pair(); }
uint64_t fire_os_getcwd(FireByteBuf *dst) { (void)dst; return FIRE_OS_ERR_FAILURE; }
uint64_t fire_os_fstat(uint64_t fd, FireStat *out) { (void)fd; (void)out; return FIRE_OS_ERR_FAILURE; }
uint64_t fire_os_lstat(const FireBytes *p, FireStat *out) { (void)p; (void)out; return FIRE_OS_ERR_FAILURE; }
uint64_t fire_os_fstatat(uint64_t d, const FireBytes *p, FireStat *out, uint64_t f) { (void)d; (void)p; (void)out; (void)f; return FIRE_OS_ERR_FAILURE; }
uint64_t fire_os_isatty(uint64_t fd) { (void)fd; return 0; }
FireBuffer *fire_os_opendir(const FireBytes *p) { (void)p; return fail_pair(); }
FireBuffer *fire_os_fdopendir(uint64_t fd) { (void)fd; return fail_pair(); }
FireBuffer *fire_os_dirfd(uint64_t h) { (void)h; return fail_pair(); }
FireBuffer *fire_os_readdir(uint64_t h, FireByteBuf *n) { (void)h; (void)n; return fail_pair(); }
FireBuffer *fire_os_dir_readbulk(uint64_t h, FireByteBuf *d) { (void)h; (void)d; return fail_pair(); }
uint64_t fire_os_closedir(uint64_t h) { (void)h; return FIRE_OS_ERR_FAILURE; }
#endif
