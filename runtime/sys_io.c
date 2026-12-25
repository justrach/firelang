// Thin POSIX/Darwin syscall wrappers: Cli, Clock, Console, mmap/Files, and Disk.
#ifdef __APPLE__
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE
#endif
#else
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#endif

#include "sys_services.h"
#include "os.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum { FIRE_MAX_MMAPS = 256, FIRE_MAX_WFILES = 16 };

// ---- CLI & Clock ----

uint64_t fire_sys_cli_arg_store(uint64_t idx) {
    const char *arg = fire_os_argv_raw(idx);
    if (!arg) return 0;
    size_t len = strlen(arg);
    uint8_t *copy = calloc(1, len ? len : 1);
    if (!copy) fire_sys_fatal("out of memory in Cli.argStore");
    if (len > 0) memcpy(copy, arg, len);
    return fire_sys_store_register_owned(copy, (uint64_t)len);
}

uint64_t fire_sys_clock_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

// ---- Console ----

static uint64_t write_all_fd(int fd, const uint8_t *p, size_t len) {
    size_t done = 0;
    while (done < len) {
        ssize_t n = write(fd, p + done, len - done);
        if (n < 0) { if (errno == EINTR) continue; return (uint64_t)done; }
        if (n == 0) break;
        done += (size_t)n;
    }
    return (uint64_t)done;
}

uint64_t fire_sys_console_write_store(uint64_t fd, uint64_t h, uint64_t off, uint64_t len) {
    if (fd != 1 && fd != 2) fire_sys_fatal("Console.writeStore fd must be 1 or 2");
    const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
    return len ? write_all_fd((int)fd, p, (size_t)len) : 0;
}

uint64_t fire_sys_console_write_view(uint64_t fd, const FireBuffer *v) {
    if (fd != 1 && fd != 2) fire_sys_fatal("Console.writeView fd must be 1 or 2");
    fire_sys_check_view(v);
    uint8_t chunk[1024];
    uint64_t total = 0;
    while (total < v->length) {
        size_t n = (size_t)(v->length - total);
        if (n > sizeof(chunk)) n = sizeof(chunk);
        for (size_t i = 0; i < n; ++i) chunk[i] = (uint8_t)v->words[total + i];
        uint64_t w = write_all_fd((int)fd, chunk, n);
        total += w;
        if (w < n) break;
    }
    return total;
}

uint64_t fire_sys_console_exit(uint64_t code) {
    fflush(stdout); fflush(stderr); exit((int)code); return 0;
}

uint64_t fire_sys_console_flush(void) {
    fflush(stdout); fflush(stderr); return 0;
}

static uint8_t g_stdin_buf[65536];
static size_t g_stdin_pos = 0, g_stdin_len = 0;

uint64_t fire_sys_console_read_line_store(uint64_t max_bytes) {
    uint64_t cap = max_bytes ? max_bytes : 65536u;
    if (cap > 268435456u) cap = 268435456u;
    size_t out_cap = cap < 256u ? (size_t)cap : 256u, out_len = 0;
    uint8_t *out = malloc(out_cap ? out_cap : 1u);
    if (!out) fire_sys_fatal("out of memory in Console.readLineStore");
    int got_any = 0;
    for (;;) {
        if (g_stdin_pos >= g_stdin_len) {
            ssize_t r = -1;
            do { r = read(STDIN_FILENO, g_stdin_buf, sizeof(g_stdin_buf)); } while (r < 0 && errno == EINTR);
            if (r <= 0) break;
            g_stdin_pos = 0; g_stdin_len = (size_t)r;
        }
        got_any = 1;
        size_t avail = g_stdin_len - g_stdin_pos;
        const uint8_t *nl = (const uint8_t *)memchr(g_stdin_buf + g_stdin_pos, '\n', avail);
        size_t take = nl ? (size_t)(nl - (g_stdin_buf + g_stdin_pos)) : avail;
        size_t room = (size_t)cap - out_len, copy_n = take < room ? take : room;
        if (out_len + copy_n > out_cap) {
            size_t ncap = out_cap;
            while (ncap < out_len + copy_n) ncap = (ncap < (size_t)(cap / 2u)) ? (ncap * 2u) : (size_t)cap;
            uint8_t *next = realloc(out, ncap ? ncap : 1u);
            if (!next) { free(out); fire_sys_fatal("out of memory growing Console.readLineStore"); }
            out = next; out_cap = ncap;
        }
        if (copy_n > 0) { memcpy(out + out_len, g_stdin_buf + g_stdin_pos, copy_n); out_len += copy_n; }
        g_stdin_pos += take;
        if (nl) { g_stdin_pos++; break; }
    }
    if (!got_any && out_len == 0) { free(out); return 0; }
    if (out_len > 0 && out[out_len - 1u] == '\r') out_len--;
    return fire_sys_store_register_owned(out, (uint64_t)out_len);
}

// ---- Files (mmap + readStore) ----

typedef struct { int used; void *base; size_t len; size_t map_len; int fd; } FireMmap;
static FireMmap g_mmaps[FIRE_MAX_MMAPS];

static const FireMmap *get_mmap(uint64_t h) {
    return (h > 0 && h < FIRE_MAX_MMAPS && g_mmaps[h].used) ? &g_mmaps[h] : NULL;
}

const void *fire_sys_mmap_raw(uint64_t mm, uint64_t *out_len, uint64_t *out_map_len) {
    const FireMmap *m = get_mmap(mm);
    if (!m) return NULL;
    if (out_len) *out_len = (uint64_t)m->len;
    if (out_map_len) *out_map_len = (uint64_t)m->map_len;
    return m->base;
}

uint64_t fire_sys_mmap_open(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    char path[4096];
    if (!fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path))) return 0;
    int slot = 0;
    for (int i = 1; i < FIRE_MAX_MMAPS; ++i) { if (!g_mmaps[i].used) { slot = i; break; } }
    if (!slot) return 0;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0) { close(fd); return 0; }
    size_t fsize = (size_t)st.st_size;
    long pg_l = sysconf(_SC_PAGESIZE);
    size_t pg = pg_l > 0 ? (size_t)pg_l : 4096u, map_len = ((fsize + pg - 1) / pg) * pg;
    void *p = mmap(NULL, map_len, PROT_READ, MAP_SHARED, fd, 0);
    if (p == MAP_FAILED) { close(fd); return 0; }
#ifdef MADV_WILLNEED
    madvise(p, map_len, MADV_WILLNEED);
#endif
    g_mmaps[slot] = (FireMmap){ .used = 1, .base = p, .len = fsize, .map_len = map_len, .fd = fd };
    return (uint64_t)slot;
}

uint64_t fire_sys_mmap_len(uint64_t mm) {
    const FireMmap *m = get_mmap(mm);
    return m ? (uint64_t)m->len : 0;
}

uint64_t fire_sys_mmap_copy(uint64_t mm, uint64_t mm_off, uint64_t dst_h, uint64_t dst_off, uint64_t n) {
    const FireMmap *m = get_mmap(mm);
    if (!m || mm_off > m->len || n > m->len - mm_off) fire_sys_fatal("Files.mmapCopy out of bounds");
    void *dst = fire_sys_store_ptr(dst_h, dst_off, n, 1);
    if (n > 0) memcpy(dst, (const uint8_t *)m->base + mm_off, (size_t)n);
    return n;
}

uint64_t fire_sys_mmap_u64(uint64_t mm, uint64_t mm_off) {
    const FireMmap *m = get_mmap(mm);
    if (!m || mm_off > m->len || m->len - mm_off < 8) fire_sys_fatal("Files.mmapU64 out of bounds");
    uint64_t v = 0; memcpy(&v, (const uint8_t *)m->base + mm_off, 8);
    return v;
}

uint64_t fire_sys_mmap_close(uint64_t mm) {
    if (mm == 0 || mm >= FIRE_MAX_MMAPS || !g_mmaps[mm].used) return 0;
    munmap(g_mmaps[mm].base, g_mmaps[mm].map_len); close(g_mmaps[mm].fd);
    memset(&g_mmaps[mm], 0, sizeof(g_mmaps[mm]));
    return 0;
}

uint64_t fire_sys_read_store(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    char path[4096];
    if (!fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path))) return 0;
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return 0; }
    long n = ftell(f);
    if (n < 0 || fseek(f, 0, SEEK_SET) != 0) { fclose(f); return 0; }
    uint8_t *buf = calloc(1, n == 0 ? 1 : (size_t)n);
    if (!buf) { fclose(f); return 0; }
    size_t got = n > 0 ? fread(buf, 1, (size_t)n, f) : 0;
    int err = ferror(f); fclose(f);
    if (err) { free(buf); return 0; }
    return fire_sys_store_register_owned(buf, (uint64_t)got);
}

// ---- Disk streaming writer + path helpers ----

static FILE *g_wfiles[FIRE_MAX_WFILES];

uint64_t fire_sys_file_open_write(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    char path[4096];
    if (!fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path))) return 0;
    int slot = 0;
    for (int i = 1; i < FIRE_MAX_WFILES; ++i) { if (!g_wfiles[i]) { slot = i; break; } }
    if (!slot) return 0;
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    g_wfiles[slot] = f;
    return (uint64_t)slot;
}

uint64_t fire_sys_file_write_store(uint64_t fh, uint64_t h, uint64_t off, uint64_t len) {
    if (fh == 0 || fh >= FIRE_MAX_WFILES || !g_wfiles[fh]) fire_sys_fatal("invalid Disk write handle");
    const void *p = fire_sys_store_ptr(h, off, len, 0);
    return len ? (uint64_t)fwrite(p, 1, (size_t)len, g_wfiles[fh]) : 0;
}

uint64_t fire_sys_file_close_write(uint64_t fh) {
    if (fh == 0 || fh >= FIRE_MAX_WFILES || !g_wfiles[fh]) return 0;
    fclose(g_wfiles[fh]); g_wfiles[fh] = NULL;
    return 0;
}

uint64_t fire_sys_file_exists(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    char path[4096];
    return fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path)) && access(path, F_OK) == 0 ? 1u : 0u;
}

uint64_t fire_sys_dir_mkdirs(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    char path[4096];
    if (!fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path)) || path[0] == '\0') return 0;
    size_t len = strlen(path);
    for (size_t i = 1; i <= len; ++i) {
        if (path[i] == '/' || path[i] == '\0') {
            char saved = path[i]; path[i] = '\0';
            if (path[0] != '\0' && mkdir(path, 0755) != 0 && errno != EEXIST) { path[i] = saved; return 0; }
            path[i] = saved;
        }
    }
    struct stat st;
    return (stat(path, &st) == 0 && S_ISDIR(st.st_mode)) ? 1u : 0u;
}

#ifndef __APPLE__
uint64_t fire_sys_decode_image_store(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    (void)path_h; (void)path_off; (void)path_len;
    return 0;
}

uint64_t fire_sys_store_decode_image(uint64_t h, uint64_t off, uint64_t len) {
    (void)h; (void)off; (void)len;
    return 0;
}
#endif
