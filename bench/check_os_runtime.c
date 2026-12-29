// Standalone C11 unit test for runtime/os.c:
// clang -std=c11 -O2 -Wall -Wextra -Werror runtime/os.c bench/check_os_runtime.c -o /tmp/check_os_runtime && /tmp/check_os_runtime
#ifdef __APPLE__
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE
#endif
#else
#ifndef _DEFAULT_SOURCE
#define _DEFAULT_SOURCE
#endif
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#endif

#include "../runtime/os.h"
#include "../runtime/float.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <time.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#ifdef __APPLE__
#if __has_include(<sys/vnode.h>)
#include <sys/vnode.h>
_Static_assert(VT_APFS == 25, "Darwin APFS object tag must match the cross-build ABI");
#endif
#endif
#include <unistd.h>

_Static_assert(sizeof(FireStat) == 14 * sizeof(uint64_t), "FireStat layout must match compiler stack slots");

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #cond); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

/* What a compiled program does itself, with the checks that the compiler has proven by then. */
static uint64_t buf_len(const FireByteBuf *b) { return b->len; }
static uint64_t buf_cap(const FireByteBuf *b) { return b->cap; }
static uint64_t buf_get(const FireByteBuf *b, uint64_t i) { CHECK(i < b->len); return b->data[i]; }
static FireByteBuf *buf_set(FireByteBuf *b, uint64_t i, uint64_t v) { CHECK(i < b->len); b->data[i] = (uint8_t)v; return b; }
static FireByteBuf *buf_trunc(FireByteBuf *b, uint64_t n) { CHECK(n <= b->len); b->len = n; return b; }
static uint64_t buf_get64(const FireByteBuf *b, uint64_t w) { uint64_t v; CHECK(w * 8 + 8 <= b->len); memcpy(&v, b->data + w * 8, 8); return v; }
static FireByteBuf *buf_set64(FireByteBuf *b, uint64_t w, uint64_t v) { CHECK(w * 8 + 8 <= b->len); memcpy(b->data + w * 8, &v, 8); return b; }

static FireBytes cbytes(const char *s) {
    return (FireBytes){(const uint8_t *)s, strlen(s)};
}

static uint64_t unwrap_pair(FireBuffer *pair, uint64_t *err_out) {
    CHECK(pair != NULL && pair->length == 2 && pair->error == 0);
    uint64_t v = pair->words[0];
    if (err_out) *err_out = pair->words[1];
    return v;
}

static uint64_t expect_ok(FireBuffer *pair) {
    uint64_t err = 999;
    uint64_t v = unwrap_pair(pair, &err);
    CHECK(err == 0);
    return v;
}

#define expect_err(pair, want) check_err((pair), (want), #pair, __LINE__)
static void check_err(FireBuffer *pair, uint64_t want_err, const char *what, int line) {
    uint64_t err = 0;
    uint64_t v = unwrap_pair(pair, &err);
    if (v != 0 || err != want_err) {
        fprintf(stderr, "%s:%d: %s returned %llu, error %llu (expected 0, error %llu), errno %d\n",
                __FILE__, line, what, (unsigned long long)v, (unsigned long long)err, (unsigned long long)want_err, errno);
        exit(EXIT_FAILURE);
    }
}

static void expect_fatal_fn(void (*fn)(void)) {
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        if (!freopen("/dev/null", "w", stderr)) _Exit(2);
        fn();
        _Exit(0);
    }
    int status = 0;
    CHECK(waitpid(pid, &status, 0) == pid);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == EXIT_FAILURE);
}

static void fatal_arg_oob(void) { (void)fire_os_arg_copy(99, NULL); }
static void fatal_buf_copy(void) {
    FireByteBuf *b = fire_os_buf_alloc(4);
    FireBytes s = cbytes("hello");
    (void)fire_os_buf_copy(b, 0, &s, 0, 5);
}
static void fatal_buf_overflow(void) { (void)fire_os_buf_alloc(FIRE_OS_MAX_BYTES + 1); }
static void fatal_buf_append_null(void) { FireByteBuf *b = fire_os_buf_alloc(0); FireBytes s = {NULL, 4}; (void)fire_os_buf_append(b, &s); }

static void test_cli(void) {
    fire_os_init_args(0, NULL);
    CHECK(fire_os_argc() == 0);
    char *argv[] = {(char *)"fprog", (char *)"--flag", (char *)"longer-argument-value", NULL};
    fire_os_init_args(3, argv);
    CHECK(fire_os_argc() == 3);

    FireByteBuf *a0 = fire_os_arg_copy(0, NULL);
    CHECK(buf_len(a0) == 5 && memcmp(a0->data, "fprog", 5) == 0);

    FireByteBuf *reused = fire_os_arg_copy(2, a0);
    CHECK(reused == a0 && buf_len(reused) == 21);
    CHECK(memcmp(reused->data, "longer-argument-value", 21) == 0);

    reused = fire_os_arg_copy(1, reused);
    CHECK(buf_len(reused) == 6 && buf_cap(reused) >= 21);
    CHECK(memcmp(reused->data, "--flag", 6) == 0);
    CHECK(fire_os_buf_free(reused) == 0);

    expect_fatal_fn(fatal_arg_oob);

    pid_t pid = fork();
    CHECK(pid >= 0);
    if (pid == 0) fire_os_exit(42);
    int st = 0;
    CHECK(waitpid(pid, &st, 0) == pid);
    CHECK(WIFEXITED(st) && WEXITSTATUS(st) == 42);
}

/* a large buffer of zeros takes memory only where it is written, also with a C library whose calloc clears fresh pages */
static long page_faults(void) { struct rusage u; CHECK(getrusage(RUSAGE_SELF, &u) == 0); return u.ru_minflt; }
static void test_bytebuf_large(void) {
    enum { MIB = 1 << 20 };
    static const uint64_t sizes[] = {MIB, 9 * MIB, 31 * MIB + 1, 120 * MIB, 298 * MIB + 5};
    for (int i = 0; i < 5; ++i) {
        const uint64_t n = sizes[i];
        long before = page_faults(); FireByteBuf *b = fire_os_buf_alloc(n);
        CHECK(buf_len(b) == n && buf_cap(b) >= n);
        for (uint64_t k = 0; k < n; k += 13ULL * MIB + 7) CHECK(buf_get(b, k) == 0);
#ifdef __linux__ /* calloc of macOS clears a block that it kept from an earlier free */
        CHECK((uint64_t)(page_faults() - before) < 64 + n / 65536); /* pages have 4 KiB */
#else
        CHECK(page_faults() >= before);
#endif
        b = buf_set(buf_set(b, 0, 1), n - 1, 2);
        CHECK(fire_os_buf_reserve(b, n) == b && buf_get(b, 0) == 1); /* nothing to do */
        b = fire_os_buf_push(b, 3); /* grows: the content moves, what is behind it is still zero */
        CHECK(buf_len(b) == n + 1 && buf_cap(b) > n);
        CHECK(buf_get(b, 0) == 1 && buf_get(b, n - 1) == 2 && buf_get(b, n) == 3);
        b = fire_os_buf_grow(buf_trunc(b, n - 1), n + 9);
        for (uint64_t k = n - 1; k < n + 9; ++k) CHECK(buf_get(b, k) == 0);
        b = fire_os_buf_reserve(b, 2 * n + 4097);
        CHECK(buf_cap(b) >= 2 * n + 4097 && buf_len(b) == n + 9 && buf_get(b, 0) == 1 && buf_get(b, n / 2) == 0);
        CHECK(fire_os_buf_free(b) == 0);
    }
}

static void test_bytebuf(void) {
    /* new and used buffers, up to and above the size that is kept for the next one */
    static const uint64_t lengths[] = {0, 1, 24, 65535, 65536, 65537, 300000};
    for (int i = 0; i < 28; ++i) {
        uint64_t n = lengths[i % 7]; int v = i & 1 ? 0 : 0x107;
        FireByteBuf *b = v ? fire_os_buf_fill(n, (uint64_t)v) : fire_os_buf_alloc(n);
        CHECK(buf_len(b) == n && buf_cap(b) >= n);
        for (uint64_t k = 0; k < n; ++k) CHECK(buf_get(b, k) == (uint64_t)(v & 255));
        CHECK(fire_os_buf_free(b) == 0);
    }
    CHECK(fire_os_buf_free(NULL) == 0);
    FireByteBuf *b = fire_os_buf_alloc(0);
    CHECK(buf_len(b) == 0 && b->error == 0 && (buf_cap(b) == 0 ? b->data == NULL : b->data != NULL));

    b = fire_os_buf_grow(b, 10);
    CHECK(buf_len(b) == 10 && buf_cap(b) >= 10);
    for (uint64_t i = 0; i < 10; ++i) CHECK(buf_get(b, i) == 0);

    b = buf_set(b, 5, 0x1ab);
    CHECK(buf_get(b, 5) == 0xab);
    b = fire_os_buf_grow(b, 4); /* no-op when <= len */
    CHECK(buf_len(b) == 10 && buf_get(b, 5) == 0xab);

    b = buf_trunc(b, 3);
    CHECK(buf_len(b) == 3 && buf_cap(b) >= 10);
    b = fire_os_buf_grow(b, 8); /* re-grow zeroes [3, 8) including stale byte 5 */
    CHECK(buf_len(b) == 8 && buf_get(b, 5) == 0);

    FireBytes src = cbytes("abcdef");
    b = fire_os_buf_copy(b, 2, &src, 1, 4); /* "bcde" at [2..6) */
    CHECK(memcmp(b->data + 2, "bcde", 4) == 0);

    b = fire_os_buf_grow(b, 5000);
    CHECK(buf_len(b) == 5000 && buf_cap(b) >= 5000);
    CHECK(memcmp(b->data + 2, "bcde", 4) == 0);
    CHECK(buf_get(b, 4999) == 0);

    /* Overlapping self-copy check */
    FireBytes self_view = {b->data, b->len};
    b = fire_os_buf_copy(b, 4, &self_view, 2, 4);
    CHECK(memcmp(b->data + 4, "bcde", 4) == 0);

    CHECK(fire_os_buf_free(b) == 0);

    /* ByteBuf push, append, get64, set64 */
    FireByteBuf *p = fire_os_buf_alloc(0);
    for (uint64_t i = 0; i < 100; ++i) p = fire_os_buf_push(p, 'A' + (i % 26));
    CHECK(buf_len(p) == 100 && buf_cap(p) >= 100);
    CHECK(buf_get(p, 0) == 'A' && buf_get(p, 99) == 'A' + (99 % 26));

    FireBytes empty_s = {NULL, 0};
    p = fire_os_buf_append(p, &empty_s);
    CHECK(buf_len(p) == 100);
    FireBytes tail_s = cbytes("-tail");
    p = fire_os_buf_append(p, &tail_s);
    CHECK(buf_len(p) == 105 && memcmp(p->data + 100, "-tail", 5) == 0);

    FireByteBuf *w = fire_os_buf_alloc(16);
    w = buf_set64(w, 0, UINT64_C(0x0102030405060708));
    w = buf_set64(w, 1, UINT64_C(0xfedcba9876543210));
    CHECK(buf_get(w, 0) == 0x08 && buf_get(w, 7) == 0x01); /* little-endian */
    CHECK(buf_get64(w, 0) == UINT64_C(0x0102030405060708));
    CHECK(buf_get64(w, 1) == UINT64_C(0xfedcba9876543210));
    CHECK(fire_os_buf_free(w) == 0);
    CHECK(fire_os_buf_free(p) == 0);

    expect_fatal_fn(fatal_buf_copy);
    expect_fatal_fn(fatal_buf_overflow);
    expect_fatal_fn(fatal_buf_append_null);
}

static void join_path(char *out, size_t cap, const char *dir, const char *leaf) {
    int n = snprintf(out, cap, "%s/%s", dir, leaf);
    CHECK(n > 0 && (size_t)n < cap);
}

static void test_io_and_stat(const char *root) {
    char p_file[512], p_link[512], p_sym[512], p_sub[512], p_denied[512];
    join_path(p_file, sizeof(p_file), root, "data.txt");
    join_path(p_link, sizeof(p_link), root, "hard.txt");
    join_path(p_sym, sizeof(p_sym), root, "sym.txt");
    join_path(p_sub, sizeof(p_sub), root, "sub");
    join_path(p_denied, sizeof(p_denied), root, "noaccess.txt");
    CHECK(mkdir(p_sub, 0755) == 0);

    FireBytes fb_file = cbytes(p_file);
    uint64_t fd = expect_ok(fire_os_open(&fb_file, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    const char *msg = "0123456789abcdef_payload";
    FireBytes payload = cbytes(msg);
    CHECK(expect_ok(fire_os_write(fd, &payload)) == payload.len);
    CHECK(fire_os_close(fd) == 0);
    CHECK(fire_os_close(fd) == FIRE_OS_ERR_INVALID);

    /* O_EXCL on existing fails */
    expect_err(fire_os_open(&fb_file, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_EXCL, 0644), FIRE_OS_ERR_FAILURE);

    /* Read + pread without advancing cursor */
    fd = expect_ok(fire_os_open(&fb_file, FIRE_O_RDONLY, 0));
    CHECK(fire_os_isatty(fd) == 0);
    /* A regular file cannot be used as the starting directory. */
    FireBytes leaf = cbytes("child");
    expect_err(fire_os_openat(fd, &leaf, FIRE_O_RDONLY, 0), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_errno() == ENOTDIR);
    FireByteBuf *rb = fire_os_buf_alloc(64);
    FireMutBytes mslice = {rb->data, 4};
    CHECK(expect_ok(fire_os_read(fd, &mslice)) == 4);
    CHECK(memcmp(rb->data, "0123", 4) == 0);

    FireMutBytes pslice = {rb->data + 10, 6};
    CHECK(expect_ok(fire_os_pread(fd, &pslice, 10)) == 6);
    CHECK(memcmp(rb->data + 10, "abcdef", 6) == 0);

    FireMutBytes rest = {rb->data + 4, 60};
    CHECK(expect_ok(fire_os_read(fd, &rest)) == payload.len - 4);
    CHECK(memcmp(rb->data, msg, payload.len) == 0);
    FireMutBytes eof_slice = {rb->data, 16};
    CHECK(expect_ok(fire_os_read(fd, &eof_slice)) == 0);
    FireMutBytes zero_mut = {NULL, 0};
    FireBytes zero_ro = {NULL, 0};
    CHECK(expect_ok(fire_os_read(fd, &zero_mut)) == 0);
    CHECK(expect_ok(fire_os_pread(fd, &zero_mut, 0)) == 0);

    /* The offset: asked for, set from each side, shared with a copy of the descriptor, and only files have one */
    int copy = dup((int)fd), ends[2]; CHECK(copy >= 0 && pipe(ends) == 0);
    CHECK(expect_ok(fire_os_seek(fd, 0, 1)) == payload.len && expect_ok(fire_os_seek(fd, 10, 0)) == 10);
    CHECK(expect_ok(fire_os_read((uint64_t)copy, &pslice)) == 6 && memcmp(rb->data + 10, "abcdef", 6) == 0);
    CHECK(expect_ok(fire_os_seek(fd, 2, 1)) == 18 && expect_ok(fire_os_seek(fd, 5, 2)) == payload.len + 5);
    CHECK(expect_ok(fire_os_read(fd, &eof_slice)) == 0 && expect_ok(fire_os_seek(fd, 0, 2)) == payload.len);
    expect_err(fire_os_seek(fd, 0, 4), FIRE_OS_ERR_INVALID);
    // the first hole is the end of the file, and there is none behind it
    CHECK(expect_ok(fire_os_seek(fd, 0, 3)) == payload.len); expect_err(fire_os_seek(fd, payload.len + 1, 3), FIRE_OS_ERR_FAILURE);
    expect_err(fire_os_seek(fd, (uint64_t)INT64_MAX + 1, 0), FIRE_OS_ERR_INVALID); expect_err(fire_os_seek(fd, UINT64_MAX, 1), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_seek(1ULL << 40, 0, 1), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_seek((uint64_t)ends[0], 0, 1), FIRE_OS_ERR_INVALID);
    CHECK(expect_ok(fire_os_seek(fd, 0, 1)) == payload.len && close(copy) == 0 && close(ends[0]) == 0 && close(ends[1]) == 0);
    expect_err(fire_os_write(fd, &zero_ro), FIRE_OS_ERR_INVALID); /* EBADF on O_RDONLY fd */

    /* Append + truncate + openat(FIRE_OS_AT_FDCWD) on dedicated file */
    char p_app[512];
    join_path(p_app, sizeof(p_app), root, "append.txt");
    FireBytes fb_app = cbytes(p_app);
    uint64_t afd = expect_ok(fire_os_openat(FIRE_OS_AT_FDCWD, &fb_app, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    CHECK(expect_ok(fire_os_write(afd, &zero_ro)) == 0);
    FireBytes ab = cbytes("ab"), cd = cbytes("cd");
    CHECK(expect_ok(fire_os_write(afd, &ab)) == 2);
    CHECK(fire_os_close(afd) == 0);
    afd = expect_ok(fire_os_openat(FIRE_OS_AT_FDCWD, &fb_app, FIRE_O_WRONLY | FIRE_O_APPEND, 0));
    CHECK(expect_ok(fire_os_write(afd, &cd)) == 2);
    FireStat st_app;
    CHECK(fire_os_fstat(afd, &st_app) == 0 && st_app.size == 4);
    CHECK(fire_os_close(afd) == 0);
    afd = expect_ok(fire_os_open(&fb_app, FIRE_O_WRONLY | FIRE_O_TRUNC, 0));
    CHECK(fire_os_fstat(afd, &st_app) == 0 && st_app.size == 0);
    CHECK(fire_os_close(afd) == 0);
    CHECK(unlink(p_app) == 0);

    /* The longest path a system takes has PATH_MAX - 1 bytes. */
    char huge[4200], slashes[PATH_MAX];
    memset(slashes, '/', sizeof(slashes));
    FireBytes fb_longest = {(const uint8_t *)slashes, PATH_MAX - 1}, fb_longer = {(const uint8_t *)slashes, PATH_MAX};
    CHECK(fire_os_close(expect_ok(fire_os_open(&fb_longest, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0))) == 0);
    expect_err(fire_os_open(&fb_longer, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0), FIRE_OS_ERR_INVALID);
    memset(huge, 'a', sizeof(huge) - 1);
    huge[sizeof(huge) - 1] = '\0';
    FireBytes fb_huge = {(const uint8_t *)huge, sizeof(huge) - 1};
    expect_err(fire_os_open(&fb_huge, FIRE_O_RDONLY, 0), FIRE_OS_ERR_INVALID);

    /* Pipe isatty check */
    int pfd[2];
    CHECK(pipe(pfd) == 0);
    CHECK(fire_os_isatty((uint64_t)pfd[0]) == 0);
    CHECK(close(pfd[0]) == 0 && close(pfd[1]) == 0);

    /* Hardlink + symlink stat verification */
    CHECK(link(p_file, p_link) == 0);
    CHECK(symlink(p_file, p_sym) == 0);

    FireStat st_fd, st_link, st_sym, st_follow, st_sub;
    CHECK(fire_os_fstat(fd, &st_fd) == 0);
    CHECK(st_fd.kind == FIRE_DT_REG && st_fd.size == payload.len);
    CHECK(st_fd.nlink == 2 && st_fd.blocks > 0 && (st_fd.mode & 0777) == 0644);
    struct stat host;
    CHECK(fstat((int)fd, &host) == 0);
    CHECK(st_fd.atime_sec == (uint64_t)host.st_atime && st_fd.mtime_sec == (uint64_t)host.st_mtime && st_fd.ctime_sec == (uint64_t)host.st_ctime);
#ifdef __APPLE__
    CHECK(st_fd.atime_nsec == (uint64_t)host.st_atimespec.tv_nsec && st_fd.mtime_nsec == (uint64_t)host.st_mtimespec.tv_nsec && st_fd.ctime_nsec == (uint64_t)host.st_ctimespec.tv_nsec);
#else
    CHECK(st_fd.atime_nsec == (uint64_t)host.st_atim.tv_nsec && st_fd.mtime_nsec == (uint64_t)host.st_mtim.tv_nsec && st_fd.ctime_nsec == (uint64_t)host.st_ctim.tv_nsec);
#endif
    CHECK(fire_os_close(fd) == 0);

    FireBytes fb_link = cbytes(p_link), fb_sym = cbytes(p_sym), fb_sub = cbytes(p_sub);
    CHECK(fire_os_lstat(&fb_link, &st_link) == 0);
    CHECK(st_link.dev == st_fd.dev && st_link.ino == st_fd.ino && st_link.nlink == 2);

    CHECK(fire_os_lstat(&fb_sym, &st_sym) == 0);
    CHECK(st_sym.kind == FIRE_DT_LNK && st_sym.ino != st_fd.ino);

    CHECK(fire_os_fstatat(FIRE_OS_AT_FDCWD, &fb_sym, &st_follow, 0) == 0);
    CHECK(st_follow.kind == FIRE_DT_REG && st_follow.ino == st_fd.ino);

    CHECK(fire_os_lstat(&fb_sub, &st_sub) == 0);
    CHECK(st_sub.kind == FIRE_DT_DIR);

    /* openat + fstatat relative to root dirfd */
    FireBytes fb_root = cbytes(root);
    uint64_t dfd = expect_ok(fire_os_open(&fb_root, FIRE_O_RDONLY | FIRE_O_DIRECTORY | FIRE_O_NOFOLLOW, 0));
    FireBytes leaf_data = cbytes("data.txt");
    FireStat st_at;
    CHECK(fire_os_fstatat(dfd, &leaf_data, &st_at, FIRE_AT_SYMLINK_NOFOLLOW) == 0);
    CHECK(st_at.ino == st_fd.ino);
    uint64_t f2 = expect_ok(fire_os_openat(dfd, &leaf_data, FIRE_O_RDONLY | FIRE_O_NOFOLLOW, 0));
    CHECK(fire_os_close(f2) == 0);
    FireBytes leaf_sym = cbytes("sym.txt");
    expect_err(fire_os_openat(dfd, &leaf_sym, FIRE_O_RDONLY | FIRE_O_NOFOLLOW, 0), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_close(dfd) == 0);

    /* Error mapping tests */
    char p_missing[512];
    join_path(p_missing, sizeof(p_missing), root, "does_not_exist");
    FireBytes fb_miss = cbytes(p_missing);
    expect_err(fire_os_open(&fb_miss, FIRE_O_RDONLY, 0), FIRE_OS_ERR_MISSING);
    CHECK(fire_os_lstat(&fb_miss, &st_at) == FIRE_OS_ERR_MISSING);
    CHECK(st_at.ino == 0 && st_at.size == 0);

    FireBytes nul_path = {(const uint8_t *)"bad\0path", 8};
    expect_err(fire_os_open(&nul_path, FIRE_O_RDONLY, 0), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_open(&fb_file, 3, 0), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_open(&fb_file, 1ULL << 20, 0), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_open(&fb_file, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_read(999999, &mslice), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_pread(0, &mslice, (uint64_t)INT64_MAX + 1), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_fstatat(FIRE_OS_AT_FDCWD, &fb_file, &st_at, 99) == FIRE_OS_ERR_INVALID);

    /* faccessat: a file of mode 0644, a link to it, a directory, and the bits that belong to others */
    const uint64_t rw = FIRE_ACCESS_READ | FIRE_ACCESS_WRITE, x = FIRE_ACCESS_EXECUTE;
    CHECK(fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_file, rw) == 0 && fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_file, 0) == 0);
    CHECK(fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_file, x) == FIRE_OS_ERR_DENIED);
    CHECK(fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_sym, x) == FIRE_OS_ERR_DENIED && fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_sym, rw) == 0);
    CHECK(fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_sub, x) == 0);
    CHECK(fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_huge, x) == FIRE_OS_ERR_INVALID && fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_file, 8) == FIRE_OS_ERR_INVALID);
    CHECK(fire_os_faccessat(1ULL << 40, &fb_file, x) == FIRE_OS_ERR_INVALID);
    CHECK(chmod(p_file, 0010) == 0 && fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_file, x) == (geteuid() ? FIRE_OS_ERR_DENIED : 0));
    CHECK(chmod(p_file, 0100) == 0 && fire_os_faccessat(FIRE_OS_AT_FDCWD, &fb_file, x) == 0 && chmod(p_file, 0644) == 0);

    if (geteuid() != 0) {
        FireBytes fb_den = cbytes(p_denied);
        uint64_t df = expect_ok(fire_os_open(&fb_den, FIRE_O_WRONLY | FIRE_O_CREAT, 0000));
        CHECK(fire_os_close(df) == 0);
        expect_err(fire_os_open(&fb_den, FIRE_O_RDONLY, 0), FIRE_OS_ERR_DENIED);
        CHECK(unlink(p_denied) == 0);
    }

    CHECK(fire_os_buf_free(rb) == 0);
}

static void test_dir(const char *root) {
    char p_long[512];
    char long_name[220];
    memset(long_name, 'x', sizeof(long_name) - 1);
    long_name[sizeof(long_name) - 1] = '\0';
    join_path(p_long, sizeof(p_long), root, long_name);
    FireBytes fb_long = cbytes(p_long);
    uint64_t lf = expect_ok(fire_os_open(&fb_long, FIRE_O_WRONLY | FIRE_O_CREAT, 0644));
    CHECK(fire_os_close(lf) == 0);

    FireBytes fb_root = cbytes(root);
    uint64_t dh = expect_ok(fire_os_opendir(&fb_root));
    FireByteBuf *name = fire_os_buf_alloc(8); /* forces growth for 219-char filename */
    int seen_data = 0, seen_sub = 0, seen_sym = 0, seen_long = 0;
    for (;;) {
        uint64_t tag = expect_ok(fire_os_readdir(dh, name));
        if (tag == 0) break;
        uint64_t dtype = tag - 1;
        if (name->len == 8 && memcmp(name->data, "data.txt", 8) == 0) {
            CHECK(dtype == FIRE_DT_REG || dtype == FIRE_DT_UNKNOWN);
            seen_data = 1;
        } else if (name->len == 3 && memcmp(name->data, "sub", 3) == 0) {
            CHECK(dtype == FIRE_DT_DIR || dtype == FIRE_DT_UNKNOWN);
            seen_sub = 1;
        } else if (name->len == 7 && memcmp(name->data, "sym.txt", 7) == 0) {
            CHECK(dtype == FIRE_DT_LNK || dtype == FIRE_DT_UNKNOWN);
            seen_sym = 1;
        } else if (name->len == sizeof(long_name) - 1 && memcmp(name->data, long_name, name->len) == 0) {
            seen_long = 1;
        }
    }
    CHECK(seen_data && seen_sub && seen_sym && seen_long);
    CHECK(fire_os_closedir(dh) == 0);
    CHECK(fire_os_closedir(dh) == FIRE_OS_ERR_INVALID);
    expect_err(fire_os_readdir(dh, name), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_dirfd(dh), FIRE_OS_ERR_INVALID);

    /* fdopendir + dirfd + fstatat test */
    uint64_t dfd = expect_ok(fire_os_open(&fb_root, FIRE_O_RDONLY | FIRE_O_DIRECTORY | FIRE_O_NOFOLLOW, 0));
    uint64_t dh2 = expect_ok(fire_os_fdopendir(dfd));
    uint64_t inner_fd = expect_ok(fire_os_dirfd(dh2));
    FireStat st;
    FireBytes leaf = cbytes("data.txt");
    CHECK(fire_os_fstatat(inner_fd, &leaf, &st, FIRE_AT_SYMLINK_NOFOLLOW) == 0);
    CHECK(st.kind == FIRE_DT_REG);
    CHECK(fire_os_closedir(dh2) == 0);

    char p_file[512];
    join_path(p_file, sizeof(p_file), root, "data.txt");
    FireBytes fb_file = cbytes(p_file);
    expect_err(fire_os_opendir(&fb_file), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_buf_free(name) == 0);
}

typedef struct { const char *root; int id; } ThreadArg;

static void *thread_worker(void *p) {
    ThreadArg *arg = (ThreadArg *)p;
    FireBytes fb_root = cbytes(arg->root);
    FireByteBuf *name = fire_os_buf_alloc(16);
    FireByteBuf *scratch = fire_os_buf_alloc(64);
    for (int iter = 0; iter < 50; ++iter) {
        uint64_t dh = expect_ok(fire_os_opendir(&fb_root));
        uint64_t dfd = expect_ok(fire_os_dirfd(dh)), seen = 0;
        for (;;) {
            uint64_t tag = expect_ok(fire_os_readdir(dh, name));
            if (tag == 0) break;
            if (name->data[0] != '.' || (name->len > 1 && (name->data[1] != '.' || name->len > 2))) ++seen;
            FireStat st;
            FireBytes nb = {name->data, name->len};
            CHECK(fire_os_fstatat(dfd, &nb, &st, FIRE_AT_SYMLINK_NOFOLLOW) == 0);
            if (st.kind == FIRE_DT_REG && name->len == 8 && memcmp(name->data, "data.txt", 8) == 0) {
                uint64_t f = expect_ok(fire_os_openat(dfd, &nb, FIRE_O_RDONLY, 0));
                scratch = fire_os_buf_grow(scratch, 128);
                FireMutBytes dst = {scratch->data, 8};
                CHECK(expect_ok(fire_os_pread(f, &dst, 10)) == 8);
                CHECK(memcmp(scratch->data, "abcdef_p", 8) == 0);
                CHECK(fire_os_close(f) == 0);
            }
        }
        CHECK(fire_os_closedir(dh) == 0);
        /* The same without a handle. On macOS a stream belongs to the descriptor then, whose number another thread
           may have used for a file a moment ago and will use again. */
        uint64_t raw = expect_ok(fire_os_open(&fb_root, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
        FireByteBuf *names = fire_os_buf_alloc(0);
        CHECK(expect_ok(fire_os_dir_readnames(raw, names)) == seen && seen > 0);
        CHECK(fire_os_buf_free(names) == 0 && fire_os_close(raw) == 0);
    }
    CHECK(fire_os_buf_free(name) == 0);
    CHECK(fire_os_buf_free(scratch) == 0);
    return NULL;
}

static void test_threads(const char *root) {
    enum { N = 4 };
    pthread_t th[N];
    ThreadArg args[N];
    for (int i = 0; i < N; ++i) {
        args[i] = (ThreadArg){root, i};
        CHECK(pthread_create(&th[i], NULL, thread_worker, &args[i]) == 0);
    }
    for (int i = 0; i < N; ++i) CHECK(pthread_join(th[i], NULL) == 0);
}

/* Streams on many threads at once: each handle works only until its closedir, and
   only closedir may release the descriptor, whichever thread reuses the number. */
static void *stream_worker(void *arg) {
    FireBytes path = cbytes(arg);
    FireByteBuf *name = fire_os_buf_alloc(0);
    uint64_t stale = 0;
    for (int round = 0; round < 2000; ++round) {
        uint64_t handle;
        if (round % 2) {
            handle = expect_ok(fire_os_opendir(&path));
        } else {
            uint64_t fd = expect_ok(fire_os_open(&path, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
            handle = expect_ok(fire_os_fdopendir(fd));
            expect_err(fire_os_fdopendir(fd), FIRE_OS_ERR_INVALID);
            CHECK(expect_ok(fire_os_dirfd(handle)) == fd);
        }
        CHECK(handle != 0 && handle != stale);
        CHECK(fire_os_close(expect_ok(fire_os_dirfd(handle))) == FIRE_OS_ERR_INVALID);
        CHECK(expect_ok(fire_os_readdir(handle, name)) != 0);
        CHECK(fire_os_closedir(handle) == 0);
        CHECK(fire_os_closedir(handle) == FIRE_OS_ERR_INVALID);
        expect_err(fire_os_readdir(handle, name), FIRE_OS_ERR_INVALID);
        expect_err(fire_os_readdir(handle + (UINT64_C(1) << 40), name), FIRE_OS_ERR_INVALID);
        stale = handle;
    }
    CHECK(fire_os_buf_free(name) == 0); /* the thread's pool keeps it for the next thread */
    return NULL;
}

static void test_streams(char *root) {
    enum { N = 8 };
    pthread_t th[N];
    for (int i = 0; i < N; ++i) CHECK(pthread_create(&th[i], NULL, stream_worker, root) == 0);
    for (int i = 0; i < N; ++i) CHECK(pthread_join(th[i], NULL) == 0);
    FireByteBuf *name = fire_os_buf_alloc(0);
    expect_err(fire_os_readdir(0, name), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_readdir(UINT64_MAX, name), FIRE_OS_ERR_INVALID);
    expect_err(fire_os_readdir((UINT64_C(1) << 32) | 2147483647, name), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_closedir(1) == FIRE_OS_ERR_INVALID);
    CHECK(fire_os_buf_free(name) == 0);
}

static void cleanup_dir(const char *root) {
    FireBytes fb = cbytes(root);
    uint64_t dh = expect_ok(fire_os_opendir(&fb));
    FireByteBuf *name = fire_os_buf_alloc(32);
    char child[512];
    for (;;) {
        uint64_t tag = expect_ok(fire_os_readdir(dh, name));
        if (tag == 0) break;
        if ((name->len == 1 && name->data[0] == '.') ||
            (name->len == 2 && name->data[0] == '.' && name->data[1] == '.')) continue;
        CHECK(name->len < 400);
        char leaf[401];
        memcpy(leaf, name->data, (size_t)name->len);
        leaf[name->len] = '\0';
        join_path(child, sizeof(child), root, leaf);
        if (tag - 1 == FIRE_DT_DIR) CHECK(rmdir(child) == 0);
        else CHECK(unlink(child) == 0);
    }
    CHECK(fire_os_closedir(dh) == 0);
    CHECK(fire_os_buf_free(name) == 0);
    CHECK(rmdir(root) == 0);
}

static void test_float(void) {
    uint64_t zero = fire_f64_from_u64(0);
    uint64_t nzero = fire_f64_neg(zero);
    CHECK(zero == 0 && fire_f64_cmp(zero, nzero) == 1);

    uint64_t a = fire_f64_from_i64((uint64_t)(int64_t)-7);
    uint64_t b = fire_f64_from_u64(2);
    uint64_t c = fire_f64_div(a, b); /* -3.5 */
    CHECK(fire_f64_cmp(c, a) == 2 && fire_f64_cmp(a, c) == 0 && fire_f64_cmp(c, c) == 1);
    CHECK((int64_t)fire_f64_to_i64(c) == -3);
    CHECK((int64_t)fire_f64_to_i64(fire_f64_floor(c)) == -4);

    uint64_t nine = fire_f64_from_u64(9);
    uint64_t three = fire_f64_sqrt(nine);
    CHECK(fire_f64_cmp(three, fire_f64_from_u64(3)) == 1);
    CHECK(fire_f64_cmp(fire_f64_pow(b, three), fire_f64_from_u64(8)) == 1);
    CHECK(fire_f64_cmp(fire_f64_mod(fire_f64_from_u64(10), three), fire_f64_from_u64(1)) == 1);
    CHECK(fire_f64_cmp(fire_f64_add(fire_f64_mul(three, b), fire_f64_sub(nine, b)), fire_f64_from_u64(13)) == 1);

    uint64_t nan_v = fire_f64_div(zero, zero);
    CHECK(fire_f64_cmp(nan_v, zero) == 3 && fire_f64_cmp(nan_v, nan_v) == 3);
    CHECK(fire_f64_to_i64(nan_v) == 0);
    CHECK(fire_f64_to_i64(fire_f64_from_u64(UINT64_MAX)) == (uint64_t)INT64_MAX);
    CHECK(fire_f64_to_i64(fire_f64_div(fire_f64_from_i64((uint64_t)INT64_MIN), b)) == (uint64_t)(INT64_MIN / 2));

    /* Parse */
    FireBytes s_pos = cbytes("3.5"), s_neg = cbytes("  -2.25xyz"), s_bad = cbytes("nonnumeric"), s_empty = {NULL, 0};
    uint64_t p_pos = fire_f64_parse(&s_pos), p_neg = fire_f64_parse(&s_neg);
    CHECK(fire_f64_cmp(fire_f64_add(p_pos, p_neg), fire_f64_parse(&(FireBytes){(const uint8_t *)"1.25", 4})) == 1);
    CHECK(fire_f64_parse(&s_bad) == 0 && fire_f64_parse(&s_empty) == 0);

    /* Format */
    FireByteBuf *dst = fire_os_buf_alloc(0);
    FireBytes f_empty = {NULL, 0}, f_2f = cbytes("%.2f"), f_d = cbytes("%+d"), f_x = cbytes("%#x"), f_wide = cbytes("%150.1f");
    CHECK(fire_f64_format(p_pos, &f_empty, dst) == 0);
    CHECK(dst->len == 3 && memcmp(dst->data, "3.5", 3) == 0);
    CHECK(fire_f64_format(p_neg, &f_2f, dst) == 0); /* appends */
    CHECK(dst->len == 8 && memcmp(dst->data, "3.5-2.25", 8) == 0);
    dst = buf_trunc(dst, 0);
    CHECK(fire_f64_format(fire_f64_from_i64((uint64_t)(int64_t)-42), &f_d, dst) == 0);
    CHECK(dst->len == 3 && memcmp(dst->data, "-42", 3) == 0);
    dst = buf_trunc(dst, 0);
    CHECK(fire_f64_format(fire_f64_from_u64(255), &f_x, dst) == 0);
    CHECK(dst->len == 4 && memcmp(dst->data, "0xff", 4) == 0);
    dst = buf_trunc(dst, 0);
    CHECK(fire_f64_format(p_pos, &f_wide, dst) == 0 && dst->len == 150);

    /* Reject bad formats cleanly without modifying dst */
    dst = buf_trunc(dst, 0);
    const char *bad_fmts[] = {"%s", "%n", "%p", "%*", "%1$d", "%%", "abc", "%d ", "%", "%.2f!", "%Lf", "%99999f"};
    for (size_t i = 0; i < sizeof(bad_fmts) / sizeof(bad_fmts[0]); ++i) {
        FireBytes bf = cbytes(bad_fmts[i]);
        CHECK(fire_f64_format(p_pos, &bf, dst) == 1 && dst->len == 0);
    }
    FireBytes nul_fmt = {(const uint8_t *)"%\0f", 3};
    CHECK(fire_f64_format(p_pos, &nul_fmt, dst) == 1 && dst->len == 0);
    CHECK(fire_os_buf_free(dst) == 0);
}

static void test_float_parse_parity(void) {
    const char *cases[] = {
        "", " ", "   \t\n\r\v\f", "+", "-", ".", "+.", "-.", "0", "-0", "+0", "0.0", "-0.0", "+0.0",
        "0.00000000", "-0.00000000", "42", "-42", "+42", "3.5", "-2.25", "  -2.25xyz",
        "123456789012345", "-123456789012345", "1234567890.12345", "0.00000000000001",
        "0.000000000000001", "1234567890123456", "99999999999999999999",
        "1e5", "1E-5", "3.5e2", "0x1.8p1", "-0x1p2", "0X10", "1.2.3", "1.", ".5", "-.5",
        "inf", "-inf", "infinity", "nan", "-nan", "nonnumeric", "123abc", "0abc", "0_1",
        "0000000000000001.5", "0.1", "0.2", "0.3", "3.14159265358979", "  1.5  "
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        FireBytes s = cbytes(cases[i]);
        uint64_t got = fire_f64_parse(&s);
        char *end = NULL;
        double d = strtod(cases[i], &end);
        uint64_t want = 0;
        if (end != cases[i]) memcpy(&want, &d, sizeof(want));
        if (isnan(d)) {
            double gd = 0;
            memcpy(&gd, &got, sizeof(gd));
            CHECK(isnan(gd));
        } else {
            CHECK(got == want);
        }
    }
}

/* Names of 1 to 205 bytes, some that begin with dots, and with bytes next to 0 and to the top bit. */
static void many_name(char *out, size_t size, const char *dir, int i) {
    static const char *const start[] = {"", ".", "..", "..."};
#ifdef __APPLE__
    static const char fill[] = "\x01n.\x7f"; /* APFS takes only UTF-8 */
#else
    static const char fill[] = "\x01\x80\xff\x7f";
#endif
    char tail[200]; int n = i % 200;
    for (int k = 0; k < n; ++k) tail[k] = fill[(k + i / 200) % 4];
    if (i < 26) snprintf(out, size, "%s/%c%s", dir, 'a' + i, i % 2 ? "x" : "");
    else snprintf(out, size, "%s/%s%03d%.*s", dir, start[i % 4], i, n, tail);
}

/* Bulk replaces the previous batch and must visit every fixture once, in any order. */
static void check_many_bulk(const char *path, FireByteBuf *dst) {
    FireBytes dir = cbytes(path);
    uint64_t fd = expect_ok(fire_os_open(&dir, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
    uint64_t inos[700], total = 0, batches = 0;
    uint8_t seen[700] = {0};
    char expected[800], leaf[256];
    struct stat st;
    for (int i = 0; i < 700; ++i) {
        many_name(expected, sizeof(expected), path, i);
        CHECK(lstat(expected, &st) == 0);
        inos[i] = st.st_ino;
    }
    CHECK(fire_os_buf_push(buf_trunc(dst, 0), 42) == dst);
    for (;;) {
        uint64_t n = expect_ok(fire_os_dir_readbulk(fd, dst)), off = 0;
        if (!n) break;
        CHECK(n <= 700 - total && dst->len <= 65536);
        for (uint64_t i = 0; i < n; ++i) {
            uint64_t header[8];
            CHECK(off + sizeof(header) <= dst->len);
            memcpy(header, dst->data + off, sizeof(header));
            off += sizeof(header);
            uint64_t len = header[7], padded = (len + 7) & ~7ULL;
            CHECK(len && len < sizeof(leaf) && off + padded <= dst->len);
            memcpy(leaf, dst->data + off, len);
            leaf[len] = 0;
            for (uint64_t j = len; j < padded; ++j) CHECK(dst->data[off + j] == 0);
            off += padded;
            CHECK(strlen(leaf) == len && fstatat((int)fd, leaf, &st, AT_SYMLINK_NOFOLLOW) == 0);
            CHECK(header[0] == FIRE_DT_REG && header[4] == st.st_ino);
            int index = 0;
            while (index < 700 && inos[index] != header[4]) ++index;
            CHECK(index < 700 && !seen[index]);
            many_name(expected, sizeof(expected), path, index);
            CHECK(strcmp(leaf, expected + strlen(path) + 1) == 0);
            seen[index] = 1;
        }
        CHECK(off == dst->len);
        total += n;
        ++batches;
    }
    CHECK(total == 700 && batches > 1 && dst->len == 0);
    CHECK(expect_ok(fire_os_dir_readbulk(fd, dst)) == 0 && dst->len == 0);
    CHECK(fire_os_close(fd) == 0);
}

static void test_wave3a_os(const char *root) {
    /* A shared conversion must keep CLOCK_MONOTONIC in nanoseconds. */
    struct timespec lo, hi;
    CHECK(clock_gettime(CLOCK_MONOTONIC, &lo) == 0);
    uint64_t ticks = fire_os_clock_ns();
    CHECK(clock_gettime(CLOCK_MONOTONIC, &hi) == 0);
    CHECK((uint64_t)lo.tv_sec * 1000000000ull + (uint64_t)lo.tv_nsec <= ticks);
    CHECK(ticks <= (uint64_t)hi.tv_sec * 1000000000ull + (uint64_t)hi.tv_nsec);

    /* now: seconds since the epoch */
    uint64_t before = (uint64_t)time(NULL), now = fire_os_now();
    CHECK(now >= before && now <= (uint64_t)time(NULL) + 1); /* time() may lag behind the clock by a tick */

    /* now_us: the same clock, and it moves by what a sleep takes */
    uint64_t us = fire_os_now_us(), slept = (nanosleep(&(struct timespec){0, 3000000}, NULL), fire_os_now_us()) - us;
    CHECK(us / 1000000 >= now && us / 1000000 - now < 60 && slept >= 2900 && slept < 60000000);

    /* environ: every NAME=value with its NUL, after what the buffer already holds */
    CHECK(setenv("FIRE_OS_TEST", "one two", 1) == 0);
    FireByteBuf *env = fire_os_buf_push(fire_os_buf_alloc(0), 'x');
    uint64_t vars = fire_os_environ(env), nuls = 0;
    for (uint64_t k = 0; k < env->len; ++k) nuls += env->data[k] == 0;
    CHECK(vars > 0 && nuls == vars && env->data[0] == 'x' && env->data[env->len - 1] == 0);
    CHECK(memmem(env->data, env->len, "\0FIRE_OS_TEST=one two", 22) != NULL || strcmp((char *)env->data + 1, "FIRE_OS_TEST=one two") == 0);
    fire_os_buf_free(env);

    /* getcwd */
    FireByteBuf *cwd = fire_os_buf_alloc(4);
    CHECK(fire_os_getcwd(cwd) == 0 && cwd->len > 0 && cwd->data[0] == '/');
    char ref_cwd[4096];
    CHECK(getcwd(ref_cwd, sizeof(ref_cwd)) != NULL);
    CHECK(cwd->len == strlen(ref_cwd) && memcmp(cwd->data, ref_cwd, cwd->len) == 0);
    CHECK(fire_os_getcwd(NULL) == FIRE_OS_ERR_INVALID);
    char missing[512];
    join_path(missing, sizeof(missing), root, "does-not-exist");
    FireBytes absent = cbytes(missing);
    CHECK(fire_os_realpath(&absent, cwd) == FIRE_OS_ERR_MISSING && !cwd->len);
    CHECK(fire_os_errno() == ENOENT);
    CHECK(fire_os_buf_free(cwd) == 0);

    /* map_file: non-empty regular file, trunc+push promote, format promote, grow promote, 0-byte, pipe, dir, invalid fd */
    char p_map[512], p_empty[512];
    join_path(p_map, sizeof(p_map), root, "map.bin");
    join_path(p_empty, sizeof(p_empty), root, "empty.bin");
    FireBytes fb_map = cbytes(p_map), fb_empty = cbytes(p_empty);
    uint64_t wfd = expect_ok(fire_os_open(&fb_map, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    FireBytes mp = cbytes("hello-mmap-world!");
    CHECK(expect_ok(fire_os_write(wfd, &mp)) == mp.len);
    CHECK(fire_os_close(wfd) == 0);
    uint64_t efd = expect_ok(fire_os_open(&fb_empty, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    CHECK(fire_os_close(efd) == 0);

    uint64_t rfd = expect_ok(fire_os_open(&fb_map, FIRE_O_RDONLY, 0));
    FireByteBuf *mb = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(rfd));
    CHECK(mb->len == mp.len && mb->cap == 0 && mb->error == mp.len && memcmp(mb->data, mp.ptr, mp.len) == 0);
    mb = buf_set(mb, 0, 'H'); /* MAP_PRIVATE COW write */
    CHECK(buf_get(mb, 0) == 'H');
    mb = buf_trunc(mb, 5); /* preserves error = orig_len for munmap */
    CHECK(mb->len == 5 && mb->cap == 0 && mb->error == mp.len);
    CHECK(fire_os_buf_free(mb) == 0); /* unmaps orig_len */

    /* trunc + push promotes mmap -> heap cleanly */
    mb = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(rfd));
    mb = buf_trunc(mb, 5);
    mb = fire_os_buf_push(mb, '!');
    CHECK(mb->len == 6 && mb->cap >= 6 && mb->error == 0 && memcmp(mb->data, "hello!", 6) == 0);
    CHECK(fire_os_buf_free(mb) == 0);

    /* Float.format on mmap dst promotes safely */
    mb = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(rfd));
    mb = buf_trunc(mb, 2);
    FireBytes fmt = cbytes("%.1f");
    CHECK(fire_f64_format(fire_f64_from_u64(3), &fmt, mb) == 0);
    CHECK(mb->error == 0 && mb->cap >= 5 && mb->len == 5 && memcmp(mb->data, "he3.0", 5) == 0);
    CHECK(fire_os_buf_free(mb) == 0);

    /* getcwd into mmap dst promotes safely */
    mb = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(rfd));
    CHECK(fire_os_getcwd(mb) == 0 && mb->error == 0 && mb->len == strlen(ref_cwd));
    CHECK(fire_os_buf_free(mb) == 0);
    CHECK(fire_os_close(rfd) == 0);

    /* >= 512-byte mmap-backed ByteBuf promoted by getcwd, arg_copy, and trunc+push (ASan regression) */
    char p_big[512], big_data[512];
    memset(big_data, 'M', sizeof(big_data));
    join_path(p_big, sizeof(p_big), root, "bigmap.bin");
    FireBytes fb_big = cbytes(p_big), big_payload = {(const uint8_t *)big_data, sizeof(big_data)};
    uint64_t bwfd = expect_ok(fire_os_open(&fb_big, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    CHECK(expect_ok(fire_os_write(bwfd, &big_payload)) == sizeof(big_data) && fire_os_close(bwfd) == 0);
    uint64_t brfd = expect_ok(fire_os_open(&fb_big, FIRE_O_RDONLY, 0));

    FireByteBuf *bm1 = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(brfd));
    CHECK(bm1->len == 512 && bm1->cap == 0 && bm1->error == 512);
    CHECK(fire_os_getcwd(bm1) == 0 && bm1->error == 0 && bm1->cap >= bm1->len);
    CHECK(bm1->len == strlen(ref_cwd) && memcmp(bm1->data, ref_cwd, bm1->len) == 0);
    CHECK(fire_os_buf_free(bm1) == 0);

    char *arg_v[] = {(char *)"fprog", (char *)"short-arg", NULL};
    fire_os_init_args(2, arg_v);
    FireByteBuf *bm2 = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(brfd));
    bm2 = fire_os_arg_copy(1, bm2);
    CHECK(bm2->error == 0 && bm2->len == 9 && bm2->cap >= 9 && memcmp(bm2->data, "short-arg", 9) == 0);
    CHECK(fire_os_buf_free(bm2) == 0);

    FireByteBuf *bm3 = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(brfd));
    bm3 = fire_os_buf_grow(bm3, 513);
    CHECK(bm3->error == 0 && bm3->len == 513 && bm3->cap >= 513 && bm3->data[0] == 'M' && bm3->data[511] == 'M' && bm3->data[512] == 0);
    CHECK(fire_os_buf_free(bm3) == 0);
    /* A mapped prefix has positive length and zero capacity. Appending must
       promote it before writing, preserving both the prefix and word padding. */
    char sub[512];
    join_path(sub, sizeof(sub), root, "sub");
    FireBytes sub_path = cbytes(sub);
    uint64_t subfd = expect_ok(fire_os_open(&sub_path, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
    const char *leaves[] = {"1234567", "12345678", "123456789"};
    for (size_t i = 0; i < 3; ++i) {
        FireBytes leaf = cbytes(leaves[i]);
        CHECK(fire_os_close(expect_ok(fire_os_openat(subfd, &leaf, FIRE_O_CREAT | FIRE_O_WRONLY, 0600))) == 0);
    }
    FireByteBuf *names = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(brfd));
    CHECK(buf_trunc(names, 8)->cap == 0);
    CHECK(expect_ok(fire_os_dir_readnames(subfd, names)) == 3);
    CHECK(names->error == 0 && names->cap >= names->len && names->len == 64);
    CHECK(memcmp(names->data, big_data, 8) == 0);
    unsigned seen = 0;
    for (size_t at = 8; at < names->len;) {
        uint64_t n = buf_get64(names, at / 8) >> 8;
        CHECK(n >= 7 && n <= 9);
        size_t next = at + 8 + ((n + 7) & ~7ULL);
        CHECK(next <= names->len && !memcmp(names->data + at + 8, leaves[n - 7], n));
        for (size_t j = at + 8 + n; j < next; ++j) CHECK(names->data[j] == 0);
        seen |= 1U << (n - 7);
        at = next;
    }
    CHECK(seen == 7 && expect_ok(fire_os_dir_readnames(subfd, names)) == 0 && names->len == 64);
#ifdef __APPLE__
    /* readdir supplies names separately from dst. These records end at byte 64.
       Vary the advertised slack and check the canary outside that capacity. */
    for (size_t cap = 64; cap <= 72; ++cap) {
        uint64_t fd = expect_ok(fire_os_open(&sub_path, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
        FireByteBuf *b = fire_os_buf_fill(80, 0xa5);
        uint64_t allocated = b->cap;
        b->cap = cap;
        CHECK(expect_ok(fire_os_dir_readnames(fd, buf_trunc(b, 8))) == 3);
        CHECK(b->len == 64 && b->cap == cap);
        for (size_t j = cap; j < 80; ++j) CHECK(b->data[j] == 0xa5);
        b->cap = allocated;
        CHECK(fire_os_close(fd) == 0 && fire_os_buf_free(b) == 0);
    }
#endif
    for (size_t i = 0; i < 3; ++i) CHECK(unlinkat((int)subfd, leaves[i], 0) == 0);
    CHECK(fire_os_close(subfd) == 0 && fire_os_buf_free(names) == 0);
    CHECK(fire_os_close(brfd) == 0 && unlink(p_big) == 0);

    /* Verify file on disk was untouched by COW write */
    rfd = expect_ok(fire_os_open(&fb_map, FIRE_O_RDONLY, 0));
    FireByteBuf *chk = fire_os_buf_alloc(32);
    FireMutBytes chk_m = {chk->data, 32};
    CHECK(expect_ok(fire_os_read(rfd, &chk_m)) == mp.len && memcmp(chk->data, "hello-mmap-world!", mp.len) == 0);
    CHECK(fire_os_buf_free(chk) == 0 && fire_os_close(rfd) == 0);

    /* 0-byte regular file */
    efd = expect_ok(fire_os_open(&fb_empty, FIRE_O_RDONLY, 0));
    FireByteBuf *eb = (FireByteBuf *)(uintptr_t)expect_ok(fire_os_map_file(efd));
    CHECK(eb->len == 0 && eb->error == 0 && (eb->cap == 0 ? eb->data == NULL : eb->data != NULL));
    CHECK(fire_os_buf_free(eb) == 0 && fire_os_close(efd) == 0);

    /* Pipe + dir + bad fd fallbacks */
    int pfd[2];
    CHECK(pipe(pfd) == 0);
    expect_err(fire_os_map_file((uint64_t)pfd[0]), FIRE_OS_ERR_INVALID);
    CHECK(close(pfd[0]) == 0 && close(pfd[1]) == 0);
    FireBytes fb_root = cbytes(root);
    uint64_t dfd = expect_ok(fire_os_open(&fb_root, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
    expect_err(fire_os_map_file(dfd), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_close(dfd) == 0);
    expect_err(fire_os_map_file(999999), FIRE_OS_ERR_INVALID);

    /* dir_readbulk parity vs fstatat on regular, empty, sparse, hardlink, symlink, fifo, subdir, sticky/setgid */
    char p_fifo[512], p_sparse[512], p_sticky[512];
    join_path(p_fifo, sizeof(p_fifo), root, "pipe.fifo");
    join_path(p_sparse, sizeof(p_sparse), root, "sparse.bin");
    join_path(p_sticky, sizeof(p_sticky), root, "sticky.txt");
    CHECK(mkfifo(p_fifo, 0640) == 0);
    FireBytes fb_sp = cbytes(p_sparse), fb_st = cbytes(p_sticky);
    uint64_t sfd = expect_ok(fire_os_open(&fb_sp, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    CHECK(ftruncate((int)sfd, 131072) == 0 && fire_os_close(sfd) == 0);
    uint64_t kfd = expect_ok(fire_os_open(&fb_st, FIRE_O_WRONLY | FIRE_O_CREAT | FIRE_O_TRUNC, 0644));
    CHECK(fchmod((int)kfd, 01755) == 0 && fire_os_close(kfd) == 0);

    uint64_t inner = expect_ok(fire_os_open(&fb_root, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
    FireByteBuf *bulk = fire_os_buf_alloc(0);
    uint64_t total = 0;
    int seen_map = 0, seen_empty = 0, seen_sparse = 0, seen_fifo = 0, seen_sub = 0, seen_sym = 0, seen_sticky = 0;
    for (;;) {
        uint64_t cnt = expect_ok(fire_os_dir_readbulk(inner, bulk));
        if (cnt == 0) break;
        CHECK(cnt <= bulk->len / 64);
        uint64_t off = 0;
        for (uint64_t i = 0; i < cnt; ++i) {
            CHECK(off + 64 <= bulk->len);
            uint64_t hdr[8];
            memcpy(hdr, bulk->data + off, 64);
            uint64_t nlen = hdr[7], pad = (nlen + 7ULL) & ~7ULL;
            CHECK(off + 64 + pad <= bulk->len);
            const uint8_t *nm = bulk->data + off + 64;
            for (uint64_t z = nlen; z < pad; ++z) CHECK(nm[z] == 0);
            CHECK(!(nlen == 1 && nm[0] == '.') && !(nlen == 2 && nm[0] == '.' && nm[1] == '.'));
            {
                FireBytes nb = {nm, nlen};
                FireStat st;
                CHECK(fire_os_fstatat(inner, &nb, &st, FIRE_AT_SYMLINK_NOFOLLOW) == 0);
                if (st.kind == FIRE_DT_DIR) { /* the number of entries plus 1 as its size, if the system says it */
                    uint64_t sfd = expect_ok(fire_os_openat(inner, &nb, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
                    FireByteBuf *in = fire_os_buf_alloc(0); st.nlink = 0;
                    st.size = hdr[5] ? 1 + expect_ok(fire_os_dir_readnames(sfd, in)) : 0;
                    CHECK(fire_os_close(sfd) == 0 && fire_os_buf_free(in) == 0);
                }
                if (hdr[0] != st.kind || hdr[1] != st.mode || hdr[2] != st.nlink || hdr[3] != st.dev ||
                    hdr[4] != st.ino || hdr[5] != st.size || hdr[6] != st.blocks) {
                    fprintf(stderr, "MISMATCH %.*s: bulk={%llu,%#llx,%llu,%llu,%llu,%llu,%llu} stat={%llu,%#llx,%llu,%llu,%llu,%llu,%llu}\n",
                            (int)nlen, (const char *)nm,
                            (unsigned long long)hdr[0], (unsigned long long)hdr[1], (unsigned long long)hdr[2],
                            (unsigned long long)hdr[3], (unsigned long long)hdr[4], (unsigned long long)hdr[5], (unsigned long long)hdr[6],
                            (unsigned long long)st.kind, (unsigned long long)st.mode, (unsigned long long)st.nlink,
                            (unsigned long long)st.dev, (unsigned long long)st.ino, (unsigned long long)st.size, (unsigned long long)st.blocks);
                    exit(EXIT_FAILURE);
                }
                if (nlen == 7 && memcmp(nm, "map.bin", 7) == 0) seen_map = 1;
                if (nlen == 9 && memcmp(nm, "empty.bin", 9) == 0) seen_empty = 1;
                if (nlen == 10 && memcmp(nm, "sparse.bin", 10) == 0) seen_sparse = 1;
                if (nlen == 9 && memcmp(nm, "pipe.fifo", 9) == 0) seen_fifo = 1;
                if (nlen == 3 && memcmp(nm, "sub", 3) == 0) seen_sub = 1;
                if (nlen == 7 && memcmp(nm, "sym.txt", 7) == 0) seen_sym = 1;
                if (nlen == 10 && memcmp(nm, "sticky.txt", 10) == 0) seen_sticky = 1;
                ++total;
            }
            off += 64 + pad;
        }
        CHECK(off == bulk->len);
    }
    CHECK(total >= 7 && seen_map && seen_empty && seen_sparse && seen_fifo && seen_sub && seen_sym && seen_sticky);
    expect_err(fire_os_dir_readbulk(inner, NULL), FIRE_OS_ERR_INVALID);
    CHECK(fire_os_close(inner) == 0);
    expect_err(fire_os_dir_readbulk(inner, bulk), FIRE_OS_ERR_INVALID);

    /* dir_readnames: the same entries with their d_type, all in one call, after what the buffer already holds */
    char p_many[512], p_one[800]; FireBytes fb_dot = cbytes(".");
    join_path(p_many, sizeof(p_many), root, "many");
    CHECK(mkdir(p_many, 0755) == 0);
    for (int i = 0; i < 700; ++i) {
        many_name(p_one, sizeof(p_one), p_many, i);
        FireBytes fb_one = cbytes(p_one);
        CHECK(fire_os_close(expect_ok(fire_os_open(&fb_one, FIRE_O_WRONLY | FIRE_O_CREAT, 0644))) == 0);
    }
    check_many_bulk(p_many, bulk);
    for (int pass = 0; pass < 2; ++pass) {
        FireBytes fb_dir = cbytes(pass ? p_many : root);
        uint64_t nfd = expect_ok(fire_os_open(&fb_dir, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0)), off = 8;
        CHECK(buf_trunc(bulk, 0) == bulk && fire_os_buf_push64(bulk, 42) == bulk);
        uint64_t cnt = expect_ok(fire_os_dir_readnames(nfd, bulk)), first;
        CHECK(cnt == (pass ? 700 : total + 1) && buf_get64(bulk, 0) == 42 && bulk->len > (pass ? 65536 : 8));
        for (uint64_t i = 0; i < cnt; ++i) {
            uint64_t head; CHECK(off + 16 <= bulk->len); memcpy(&head, bulk->data + off, 8);
            uint64_t nlen = head >> 8, pad = (nlen + 7ULL) & ~7ULL;
            CHECK(nlen > 0 && off + 8 + pad <= bulk->len);
            for (uint64_t z = nlen; z < pad; ++z) CHECK(bulk->data[off + 8 + z] == 0);
            FireBytes nb = {bulk->data + off + 8, nlen}; FireStat st;
            CHECK(!(nlen == 1 && nb.ptr[0] == '.') && !(nlen == 2 && nb.ptr[0] == '.' && nb.ptr[1] == '.'));
            CHECK(fire_os_fstatat(nfd, &nb, &st, FIRE_AT_SYMLINK_NOFOLLOW) == 0);
            CHECK((head & 255) == st.kind || (head & 255) == FIRE_DT_UNKNOWN);
            off += 8 + pad;
        }
        CHECK(off == bulk->len);
        /* the descriptor is at its end and still open */
        CHECK(expect_ok(fire_os_dir_readnames(nfd, bulk)) == 0 && bulk->len == off);
        first = expect_ok(fire_os_openat(nfd, &fb_dot, FIRE_O_RDONLY | FIRE_O_DIRECTORY, 0));
        CHECK(fire_os_close(first) == 0 && fire_os_close(nfd) == 0);
        expect_err(fire_os_dir_readnames(nfd, bulk), FIRE_OS_ERR_INVALID);
        expect_err(fire_os_dir_readnames(nfd, NULL), FIRE_OS_ERR_INVALID);
        CHECK(fire_os_buf_push(bulk, 1) == bulk);
        expect_err(fire_os_dir_readnames(nfd, bulk), FIRE_OS_ERR_INVALID);
    }
    for (int i = 0; i < 700; ++i) {
        many_name(p_one, sizeof(p_one), p_many, i);
        CHECK(unlink(p_one) == 0);
    }
    CHECK(rmdir(p_many) == 0);
    CHECK(fire_os_buf_free(bulk) == 0);
    CHECK(unlink(p_map) == 0 && unlink(p_empty) == 0 && unlink(p_sparse) == 0 && unlink(p_fifo) == 0 && unlink(p_sticky) == 0);
}

/* A command with its NUL. */
#define CMD(s) (&(FireBytes){(const uint8_t *)(s), sizeof(s)})
static void test_proc(const char *root) {
    enum { INVALID = FIRE_OS_ERR_INVALID };
    CHECK(expect_ok(fire_os_system(CMD("exit 7"))) == 7 * 256 && expect_ok(fire_os_system(CMD(""))) == 0);
    CHECK(expect_ok(fire_os_system(CMD("kill -TERM $$"))) == SIGTERM);
    FireBytes cut = cbytes("exit 7"), none = {NULL, 0};
    expect_err(fire_os_system(&cut), INVALID); expect_err(fire_os_system(&none), INVALID); expect_err(fire_os_system(NULL), INVALID);
    expect_err(fire_os_popen(&cut, 0), INVALID); expect_err(fire_os_popen(NULL, 1), INVALID); expect_err(fire_os_popen(CMD("true"), 2), INVALID);

    /* The low half of a handle is a descriptor that nothing but pclose closes. */
    uint64_t in = expect_ok(fire_os_popen(CMD("printf abc; exit 2"), 0)), fd = in & 0xffffffffU, dir_fd;
    CHECK(in >> 32 != 0 && fd > 2 && fire_os_close(fd) == INVALID && fire_os_closedir(in) == INVALID);
    uint8_t got[8]; FireMutBytes dst = {got, sizeof got}; uint64_t n = 0;
    while ((n = expect_ok(fire_os_read(fd, &dst))) != 0) CHECK(n == 3 && !memcmp(got, "abc", 3));
    expect_err(fire_os_pclose(in + (1ULL << 32)), INVALID); expect_err(fire_os_pclose(fd), INVALID); expect_err(fire_os_pclose(UINT64_MAX), INVALID);
    CHECK(expect_ok(fire_os_pclose(in)) == 2 * 256);
    expect_err(fire_os_pclose(in), INVALID);

    /* A directory in the same slot has another generation, and neither kind of handle works for the other. */
    FireBytes where = cbytes(root), text = cbytes("some text\n");
    uint64_t dir = expect_ok(fire_os_opendir(&where));
    CHECK((dir_fd = expect_ok(fire_os_dirfd(dir))) == fd && dir != in);
    expect_err(fire_os_pclose(dir), INVALID); expect_err(fire_os_pipe_write(dir, &text), INVALID); expect_err(fire_os_dirfd(in), INVALID);
    CHECK(fire_os_closedir(dir) == 0);

    /* No command gets the pipe of another one, or this one would wait for as long as sleep does. */
    char cmd[200]; snprintf(cmd, sizeof cmd, "cat > %s/piped", root);
    uint64_t out = expect_ok(fire_os_popen(&(FireBytes){(uint8_t *)cmd, sizeof cmd}, 1));
    struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
    CHECK(expect_ok(fire_os_system(CMD("sleep 20 > /dev/null 2>&1 &"))) == 0);
    CHECK(expect_ok(fire_os_pipe_write(out, &text)) == text.len && expect_ok(fire_os_pclose(out)) == 0);
    clock_gettime(CLOCK_MONOTONIC, &t1); CHECK(t1.tv_sec - t0.tv_sec < 15);
    struct stat st; snprintf(cmd, sizeof cmd, "%s/piped", root); CHECK(stat(cmd, &st) == 0 && (uint64_t)st.st_size == text.len && unlink(cmd) == 0);

    /* Without a reader there is an error, and the signal is as before. */
    uint64_t gone = expect_ok(fire_os_popen(CMD("exit 1"), 1)), err = 0;
    while (!err) unwrap_pair(fire_os_pipe_write(gone, &text), &err);
    CHECK(err == FIRE_OS_ERR_FAILURE && expect_ok(fire_os_pclose(gone)) == 256);
    CHECK(signal(SIGPIPE, SIG_DFL) == SIG_DFL);
}

/* argv as fire_os_run takes it: each part with its NUL, the last one's being that of the literal. */
#define RUN(s, capture) fire_os_run(&(FireBytes){(const uint8_t *)(s), sizeof(s)}, capture, out, err)
static void *run_some(void *at) {
    FireByteBuf *out = fire_os_buf_alloc(0), *err = fire_os_buf_alloc(0); char want[64];
    for (int i = 0; i < 60; ++i) {
        out->len = err->len = 0; char cmd[96]; int k = *(int *)at * 1000 + i, n = snprintf(cmd, sizeof cmd, "sh%c-c%cecho %d; echo e%d >&2; exit %d", 0, 0, k, k, i % 7);
        CHECK(expect_ok(fire_os_run(&(FireBytes){(uint8_t *)cmd, (uint64_t)n + 1}, 1, out, err)) == (uint64_t)(i % 7) * 256);
        n = snprintf(want, sizeof want, "%d\n", k); CHECK(out->len == (uint64_t)n && !memcmp(out->data, want, out->len));
        n = snprintf(want, sizeof want, "e%d\n", k); CHECK(err->len == (uint64_t)n && !memcmp(err->data, want, err->len));
    }
    fire_os_buf_free(out); fire_os_buf_free(err); return NULL;
}
static void test_run(const char *root) {
    enum { INVALID = FIRE_OS_ERR_INVALID };
    FireByteBuf *out = fire_os_buf_alloc(0), *err = fire_os_buf_alloc(0); char got[4200], was[4096], here[4096]; struct stat st;
    /* Arguments arrive as they are, empty ones too, and what is written is added. */
    CHECK(expect_ok(RUN("printf\0<%s>\0a b\0\0'$HOME\"\\\0-n\0\n", 1)) == 0 && out->len == 24 && !memcmp(out->data, "<a b><><'$HOME\"\\><-n><\n>", 24) && err->len == 0);
    CHECK(expect_ok(RUN("sh\0-c\0echo x; echo y >&2; exit 3", 1)) == 3 * 256 && out->len == 26 && !memcmp(out->data + 24, "x\n", 2) && err->len == 2 && !memcmp(err->data, "y\n", 2));
    CHECK(expect_ok(RUN("sh\0-c\0kill -TERM $$", 1)) == SIGTERM && expect_ok(RUN("cat", 1)) == 0 && out->len == 26);
    /* Much on both at once: neither may wait for the other. */
    out->len = err->len = 0;
    CHECK(expect_ok(RUN("sh\0-c\0i=0; while [ $i -lt 9 ]; do head -c 100000 /dev/zero; head -c 90000 /dev/zero >&2; i=$((i+1)); done", 1)) == 0 && out->len == 900000 && err->len == 810000);
    /* What still has the other end counts, not only the program. */
    out->len = err->len = 0; CHECK(expect_ok(RUN("sh\0-c\0(sleep 0.3; echo late) & exit 0", 1)) == 0 && out->len == 5);
    /* Proc.run preserves the error from posix_spawnp. macOS 15 reports
       ENOENT for this path, while newer systems return ENOTDIR. */
    char path[] = "/dev/null/x";
    char *args[] = {path, NULL}, *env[] = {NULL};
    pid_t pid;
    int path_error = posix_spawnp(&pid, path, NULL, NULL, args, env);
#ifdef __APPLE__
    CHECK(path_error == ENOTDIR || path_error == ENOENT);
#else
    CHECK(path_error == ENOTDIR);
#endif
    /* It cannot be started. */
    out->len = err->len = 0;
    for (uint64_t c = 0; c < 2; ++c) {
        expect_err(RUN("no-such-program-anywhere", c), FIRE_OS_ERR_MISSING); CHECK(fire_os_errno() == ENOENT);
        expect_err(RUN("", c), FIRE_OS_ERR_MISSING); CHECK(fire_os_errno() == ENOENT);
        expect_err(RUN("/", c), FIRE_OS_ERR_DENIED); CHECK(fire_os_errno() == EACCES);
        expect_err(RUN("/dev/null/x", c), path_error == ENOTDIR ? INVALID : FIRE_OS_ERR_MISSING);
        CHECK(fire_os_errno() == (uint64_t)path_error);
    }
    CHECK(out->len == 0 && err->len == 0);
    expect_err(fire_os_run(NULL, 0, out, err), INVALID); expect_err(fire_os_run(&(FireBytes){(const uint8_t *)"ls", 2}, 0, out, err), INVALID); expect_err(RUN("true", 2), INVALID);
    expect_err(fire_os_run(&(FireBytes){NULL, 0}, 0, out, err), INVALID); expect_err(fire_os_run(&(FireBytes){(const uint8_t *)"ls", 3}, 1, NULL, err), INVALID);
    /* Without capture it has the streams and the directory of this process. */
    CHECK(getcwd(was, sizeof was)); FireBytes where = cbytes(root), back = cbytes(was), no = cbytes("no/such");
    CHECK(fire_os_chdir(&no) == FIRE_OS_ERR_MISSING && fire_os_errno() == ENOENT && fire_os_chdir(&where) == 0);
    int file = open("run", O_CREAT | O_RDWR | O_TRUNC, 0600), old = dup(1); CHECK(file >= 0 && old >= 0 && dup2(file, 1) == 1);
    uint64_t rc = expect_ok(RUN("sh\0-c\0pwd -P; exit 5", 0)); CHECK(dup2(old, 1) == 1 && close(old) == 0); CHECK(rc == 5 * 256 && out->len == 0);
    CHECK(realpath(".", here) && pread(file, got, sizeof got, 0) == (ssize_t)strlen(here) + 1 && !memcmp(got, here, strlen(here)));
    /* The owner is in the stat record. */
    FireStat f; FireBytes name = cbytes("run"); CHECK(fire_os_lstat(&name, &f) == 0 && stat("run", &st) == 0 && f.owner == ((uint64_t)st.st_gid << 32 | st.st_uid));
    if (chown("run", 4000000001u, 4000000002u) == 0) CHECK(fire_os_lstat(&name, &f) == 0 && f.owner == (4000000002ULL << 32 | 4000000001u));
    close(file); CHECK(unlink("run") == 0 && fire_os_chdir(&back) == 0);
    /* A program gets no other descriptor, and the signals as they are at first. */
    int ends[2]; CHECK(pipe(ends) == 0 && fcntl(ends[0], F_SETFD, FD_CLOEXEC) == 0 && fcntl(ends[1], F_SETFD, FD_CLOEXEC) == 0);
    CHECK(fire_os_ignore_sigpipe() == 0); FireBytes text = cbytes("x"); close(ends[0]);
    expect_err(fire_os_write((uint64_t)ends[1], &text), FIRE_OS_ERR_FAILURE); CHECK(fire_os_errno() == EPIPE); close(ends[1]);
    CHECK(expect_ok(RUN("sh\0-c\0kill -PIPE $$; exit 0", 1)) == SIGPIPE && signal(SIGPIPE, SIG_DFL) == SIG_IGN);
    /* Several threads at once: each gets what its own program writes and does not wait for the others'. */
    pthread_t t[4]; int id[4]; struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
    for (int i = 0; i < 4; ++i) { id[i] = i; CHECK(pthread_create(&t[i], NULL, run_some, &id[i]) == 0); }
    CHECK(expect_ok(RUN("sh\0-c\0sleep 0.2; echo end", 1)) == 0 && out->len == 4);
    for (int i = 0; i < 4; ++i) CHECK(pthread_join(t[i], NULL) == 0);
    clock_gettime(CLOCK_MONOTONIC, &t1); CHECK(t1.tv_sec - t0.tv_sec < 60);
    fire_os_buf_free(out); fire_os_buf_free(err);
}

int main(void) {
    char tmpl[] = "/tmp/fire-os-test.XXXXXX";
    char *root = mkdtemp(tmpl);
    CHECK(root != NULL);

    test_cli();
    test_bytebuf_large();
    test_bytebuf();
    test_float();
    test_float_parse_parity();
    test_io_and_stat(root);
    test_dir(root);
    test_wave3a_os(root);
    test_threads(root);
    test_streams(root);
    test_proc(root);
    test_run(root);
    cleanup_dir(root);

    printf("check_os_runtime: all tests passed\n");
    return 0;
}
