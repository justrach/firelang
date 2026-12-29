/* Windows OS boundary: UTF-8 in Fire, UTF-16 in Win32. */
#ifdef _WIN32
enum { POOL_CAP = 65536 };
#include <errno.h>
#include <fcntl.h>
#include <io.h>
#include <limits.h>
#include <stdio.h>
#include <time.h>
#include <windows.h>
#include <shellapi.h>
#define FIRE_OS_IMPLEMENTATION
#include "os.h"

static void buf_unmap(FireByteBuf *b) { UnmapViewOfFile(b->data); }

void fire_os_init_args(int argc, char **argv) {
    _setmode(0, _O_BINARY);
    _setmode(1, _O_BINARY);
    _setmode(2, _O_BINARY);
    if (!argv || argc < 1) return;
    wchar_t **wide = CommandLineToArgvW(GetCommandLineW(), &argc);
    char **args = calloc((size_t)argc + 1, sizeof(char *));
    if (!wide || !args) os_fatal("cannot read command line");
    for (int i = 0; i < argc; ++i) {
        int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide[i], -1, NULL, 0, NULL, NULL);
        if (!n || !(args[i] = malloc(n)) || !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS,
            wide[i], -1, args[i], n, NULL, NULL)) os_fatal("invalid argument");
    }
    LocalFree(wide); g_argc = argc; g_argv = (const char *const *)args;
}
static volatile LONG64 g_writes; /* low half: writes under way in any thread; high half: calls of fire_os_exit */
_Noreturn void fire_os_exit(uint64_t code) { /* the first call ends the process, once the writes of other threads are complete */
    if (InterlockedExchangeAdd64(&g_writes, 1LL << 32) >> 32) Sleep(INFINITE);
    while ((uint32_t)InterlockedExchangeAdd64(&g_writes, 0)) Sleep(1);
    fflush(NULL); exit((int)(code & 0xffU));
}

static FIRE_TLS BufPool g_pool;
static inline BufPool *pool(void) { return &g_pool; }
static void buf_fill_data(FireByteBuf *b, uint64_t len, int v) {
    if (!b->cap && !v) {
        b->data = calloc(1, (size_t)len);
        if (!b->data) os_fatal("cannot allocate ByteBuf data");
        b->cap = len;
        return;
    }
    if (len > b->cap) {
        uint8_t *p = realloc(b->data, (size_t)len);
        if (!p) os_fatal("cannot allocate ByteBuf data");
        b->data = p;
        b->cap = len;
    }
    memset(b->data, v, (size_t)len);
}

/* Never expose raw process handles as Fire integers. Directory streams own
   their fd until closedir, the pipes of commands until pclose; generation tags
   reject stale stream handles. */
enum { SLOTS = 16384, DIR_BYTES = 16384, DIR_TAG = 1 << 30, SHARE = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE };
typedef struct { HANDLE h; DWORD gen; BYTE *buf; FILE_ID_BOTH_DIR_INFO *next; FILE *pipe; } Slot;
static Slot slots[SLOTS];
static SRWLOCK lock = SRWLOCK_INIT;
static Slot *lookup(uint64_t fd) {
    Slot *s = &slots[fd % SLOTS];
    return s->h && s->gen == fd / SLOTS ? s : NULL;
}
static HANDLE borrow(uint64_t fd) {
    HANDLE h = INVALID_HANDLE_VALUE;
    AcquireSRWLockShared(&lock);
    Slot *s = lookup(fd);
    HANDLE original = fd < 3 ? GetStdHandle((DWORD)(STD_INPUT_HANDLE - fd)) : s ? s->h : NULL;
    if (original && original != INVALID_HANDLE_VALUE && !DuplicateHandle(GetCurrentProcess(), original,
        GetCurrentProcess(), &h, 0, FALSE, DUPLICATE_SAME_ACCESS)) h = INVALID_HANDLE_VALUE;
    ReleaseSRWLockShared(&lock);
    return h;
}
static uint64_t winerr(DWORD e) {
    switch (e) {
        case ERROR_FILE_NOT_FOUND: case ERROR_PATH_NOT_FOUND: return FIRE_OS_ERR_MISSING;
        case ERROR_SHARING_VIOLATION: case ERROR_ACCESS_DENIED: return FIRE_OS_ERR_DENIED;
        case ERROR_INVALID_NAME: case ERROR_DIRECTORY: case ERROR_INVALID_HANDLE: return FIRE_OS_ERR_INVALID;
        default: return FIRE_OS_ERR_FAILURE;
    }
}
static FireBuffer *failure(void) { return make_pair(0, FIRE_OS_ERR_FAILURE); }
static uint64_t finish(uint64_t fd, int stream) {
    AcquireSRWLockExclusive(&lock);
    Slot *s = lookup(fd);
    if (!s || s->pipe || !!s->buf != stream) { ReleaseSRWLockExclusive(&lock); return FIRE_OS_ERR_INVALID; }
    HANDLE h = s->h; free(s->buf); s->buf = NULL; s->next = NULL; s->h = NULL;
    s->gen = (s->gen + 1) & 65535;
    ReleaseSRWLockExclusive(&lock);
    return CloseHandle(h) ? 0 : FIRE_OS_ERR_FAILURE;
}
uint64_t fire_os_close(uint64_t fd) { return finish(fd, 0); }
static uint64_t take_slot(HANDLE h, FILE *pipe) { /* the new descriptor, 0 if there is none left */
    uint64_t fd = 0;
    AcquireSRWLockExclusive(&lock);
    for (int i = 3; !fd && i < SLOTS; ++i) if (!slots[i].h) { slots[i].h = h; slots[i].pipe = pipe; fd = slots[i].gen * SLOTS + i; }
    ReleaseSRWLockExclusive(&lock); return fd;
}

static wchar_t *path_at(uint64_t fd, const FireBytes *p) {
    if (!p || !p->ptr || !p->len || p->len > 4 * 32767 || memchr(p->ptr, 0, p->len)) return NULL;
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)p->ptr, (int)p->len, NULL, 0);
    if (n <= 0 || n >= 32767) return NULL;
    int rel = fd != FIRE_OS_AT_FDCWD && p->ptr[0] != '/' && p->ptr[0] != '\\' && !(p->len >= 2 && p->ptr[1] == ':');
    wchar_t *w = malloc((rel ? 32768 : n + 1) * sizeof(wchar_t));
    if (!w) return NULL;
    DWORD base = 0;
    if (rel) {
        HANDLE h = borrow(fd);
        if (h == INVALID_HANDLE_VALUE) { free(w); return NULL; }
        base = GetFinalPathNameByHandleW(h, w, 32768, FILE_NAME_NORMALIZED);
        CloseHandle(h);
        if (!base || base >= 32766U - (DWORD)n) { free(w); return NULL; }
        if (w[base - 1] != L'\\') w[base++] = L'\\';
    }
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)p->ptr, (int)p->len, w + base, n)) { free(w); return NULL; }
    w[base + n] = 0;
    for (int i = 0; i < n; ++i) if (w[base + i] == L'/') w[base + i] = L'\\';
    return w;
}
FireBuffer *fire_os_openat(uint64_t d, const FireBytes *p, uint64_t f, uint64_t mode) {
    (void)mode;
    int acc = f & FIRE_O_ACCMODE, dir = !!(f & FIRE_O_DIRECTORY);
    if (f > 1023 || acc == 3 || (dir && (acc || (f & (FIRE_O_CREAT | FIRE_O_TRUNC)))) ||
        ((f & FIRE_O_TRUNC) && (!acc || (f & FIRE_O_NOFOLLOW)))) return invalid();
    wchar_t *w = path_at(d, p);
    if (!w) return invalid();
    DWORD access = acc != FIRE_O_WRONLY ? GENERIC_READ : 0;
    if (acc) access |= (f & FIRE_O_APPEND) ? FILE_APPEND_DATA : GENERIC_WRITE;
    DWORD create = (f & FIRE_O_CREAT) ? ((f & FIRE_O_EXCL) ? CREATE_NEW : (f & FIRE_O_TRUNC) ? CREATE_ALWAYS : OPEN_ALWAYS)
                                         : (f & FIRE_O_TRUNC) ? TRUNCATE_EXISTING : OPEN_EXISTING;
    DWORD attr = (dir ? FILE_FLAG_BACKUP_SEMANTICS : 0) | ((f & FIRE_O_NOFOLLOW) ? FILE_FLAG_OPEN_REPARSE_POINT : 0);
    HANDLE h = CreateFileW(w, access, SHARE, NULL, create, attr, NULL);
    DWORD err = GetLastError(); free(w);
    if (h == INVALID_HANDLE_VALUE) return make_pair(0, winerr(err));
    BY_HANDLE_FILE_INFORMATION info;
    if ((dir || (f & FIRE_O_NOFOLLOW)) && (!GetFileInformationByHandle(h, &info) ||
        (dir && !(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) ||
        ((f & FIRE_O_NOFOLLOW) && (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)))) {
        CloseHandle(h); return invalid();
    }
    uint64_t fd = take_slot(h, NULL);
    if (!fd) CloseHandle(h);
    return fd ? make_pair(fd, 0) : failure();
}
FireBuffer *fire_os_open(const FireBytes *p, uint64_t f, uint64_t m) { return fire_os_openat(FIRE_OS_AT_FDCWD, p, f, m); }
static FireBuffer *transfer(uint64_t fd, void *buf, uint64_t len, int write, uint64_t off) {
    if (len && !buf) return invalid();
    HANDLE h = borrow(fd);
    if (h == INVALID_HANDLE_VALUE) return invalid();
    if (off != UINT64_MAX) {
        HANDLE r = ReOpenFile(h, GENERIC_READ, SHARE, 0); CloseHandle(h); h = r;
        if (h == INVALID_HANDLE_VALUE) return invalid();
        LARGE_INTEGER pos; pos.QuadPart = off;
        if (!SetFilePointerEx(h, pos, NULL, FILE_BEGIN)) { CloseHandle(h); return invalid(); }
    }
    DWORD n = len > INT_MAX ? INT_MAX : (DWORD)len, done = 0;
    if (write && InterlockedExchangeAdd64(&g_writes, 1) >> 32) { InterlockedDecrement64(&g_writes); Sleep(INFINITE); }
    BOOL ok = write ? WriteFile(h, buf, n, &done, NULL) : ReadFile(h, buf, n, &done, NULL);
    DWORD err = GetLastError(); CloseHandle(h);
    if (write) InterlockedDecrement64(&g_writes);
    if (!ok && !write && (err == ERROR_BROKEN_PIPE || err == ERROR_HANDLE_EOF)) return make_pair(0, 0);
    return ok ? make_pair(done, 0) : failure();
}
FireBuffer *fire_os_write(uint64_t fd, const FireBytes *s) { return s ? transfer(fd, (void *)s->ptr, s->len, 1, UINT64_MAX) : invalid(); }
FireBuffer *fire_os_read(uint64_t fd, const FireMutBytes *d) { return d ? transfer(fd, d->ptr, d->len, 0, UINT64_MAX) : invalid(); }
FireBuffer *fire_os_pread(uint64_t fd, const FireMutBytes *d, uint64_t off) { return d && off <= INT64_MAX ? transfer(fd, d->ptr, d->len, 0, off) : invalid(); }
FireBuffer *fire_os_seek(uint64_t fd, uint64_t off, uint64_t from) {
    HANDLE h = off > INT64_MAX || from > 2 ? INVALID_HANDLE_VALUE : borrow(fd); LARGE_INTEGER to = {.QuadPart = (int64_t)off}, at = {0};
    if (h == INVALID_HANDLE_VALUE) return invalid();
    /* a handle that is copied shares its offset, and only a file on a disk has one */
    BOOL ok = GetFileType(h) == FILE_TYPE_DISK && SetFilePointerEx(h, to, &at, from == 0 ? FILE_BEGIN : from == 1 ? FILE_CURRENT : FILE_END);
    CloseHandle(h); return ok ? make_pair((uint64_t)at.QuadPart, 0) : invalid();
}
FireBuffer *fire_os_map_file(uint64_t fd) {
    HANDLE h = borrow(fd); LARGE_INTEGER size;
    if (h == INVALID_HANDLE_VALUE) return invalid();
    // Pipes can report zero size but must be streamed, not treated as empty files.
    if (GetFileType(h) != FILE_TYPE_DISK || !GetFileSizeEx(h, &size) || (uint64_t)size.QuadPart > FIRE_OS_MAX_BYTES) {
        CloseHandle(h); return invalid();
    }
    /* A view has no capacity, so that the first push copies it: its header is never one of the pool, which has one. */
    FireByteBuf *b = size.QuadPart ? calloc(1, sizeof(FireByteBuf)) : fire_os_buf_alloc(0);
    if (size.QuadPart) {
        HANDLE map = b ? CreateFileMappingW(h, NULL, PAGE_WRITECOPY, 0, 0, NULL) : NULL;
        if (map) { b->data = MapViewOfFile(map, FILE_MAP_COPY, 0, 0, size.QuadPart); CloseHandle(map); }
        if (!b || !b->data) { free(b); CloseHandle(h); return failure(); }
        b->len = b->error = size.QuadPart;
    }
    CloseHandle(h); return make_pair((uintptr_t)b, 0);
}

static int utf8(FireByteBuf *b, const wchar_t *w, int len) {
    int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, w, len, NULL, 0, NULL, NULL);
    b->len = 0;
    if (!n) return 0;
    buf_ensure_cap(b, n);
    b->len = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, w, len, (char *)b->data, n, NULL, NULL);
    return b->len != 0;
}
uint64_t fire_os_environ(FireByteBuf *dst) {
    wchar_t *all = GetEnvironmentStringsW(); uint64_t count = 0;
    for (wchar_t *e = all; e && *e; e += wcslen(e) + 1) {
        int n = WideCharToMultiByte(CP_UTF8, 0, e, -1, NULL, 0, NULL, NULL);
        if (*e == L'=' || n <= 0) continue; /* the per-drive directories are not variables */
        uint64_t at = dst->len;
        fire_os_buf_grow(dst, at + (uint64_t)n);
        WideCharToMultiByte(CP_UTF8, 0, e, -1, (char *)dst->data + at, n, NULL, NULL); ++count;
    }
    if (all) FreeEnvironmentStringsW(all);
    return count;
}
uint64_t fire_os_getcwd(FireByteBuf *dst) {
    if (!dst) return FIRE_OS_ERR_INVALID;
    DWORD n = GetCurrentDirectoryW(0, NULL);
    wchar_t *w = n ? malloc(n * sizeof(*w)) : NULL;
    DWORD len = w ? GetCurrentDirectoryW(n, w) : 0;
    int ok = len && len < n && utf8(dst, w, len);
    free(w); return ok ? 0 : FIRE_OS_ERR_FAILURE;
}
uint64_t fire_os_chdir(const FireBytes *path) {
    wchar_t *w = path_at(FIRE_OS_AT_FDCWD, path); if (!w) return FIRE_OS_ERR_INVALID;
    BOOL ok = SetCurrentDirectoryW(w); DWORD err = GetLastError(); free(w); return ok ? 0 : winerr(err);
}
uint64_t fire_os_errno(void) { return GetLastError(); }
uint64_t fire_os_ignore_sigpipe(void) { return 0; } /* there is no such signal */
static uint64_t kind(DWORD attr) {
    return (attr & FILE_ATTRIBUTE_REPARSE_POINT) ? FIRE_DT_LNK : (attr & FILE_ATTRIBUTE_DIRECTORY) ? FIRE_DT_DIR : FIRE_DT_REG;
}
/* Win32 timestamps count 100 ns intervals since 1601. */
static void stat_time(LARGE_INTEGER t, uint64_t *sec, uint64_t *nsec) {
    *sec = (uint64_t)t.QuadPart / 10000000 - 11644473600ULL;
    *nsec = (uint64_t)t.QuadPart % 10000000 * 100;
}
static uint64_t stat_handle(HANDLE h, FireStat *out) {
    BY_HANDLE_FILE_INFORMATION i; FILE_STANDARD_INFO std; FILE_BASIC_INFO times;
    *out = (FireStat){0};
    if (h == INVALID_HANDLE_VALUE) return FIRE_OS_ERR_INVALID;
    BOOL ok = GetFileInformationByHandle(h, &i) && GetFileInformationByHandleEx(h, FileStandardInfo, &std, sizeof(std)) &&
              GetFileInformationByHandleEx(h, FileBasicInfo, &times, sizeof(times));
    CloseHandle(h);
    if (!ok) return FIRE_OS_ERR_FAILURE;
    out->kind = kind(i.dwFileAttributes);
    out->mode = (out->kind << 12) | (out->kind == FIRE_DT_DIR ? 0777 : 0666);
    if (i.dwFileAttributes & FILE_ATTRIBUTE_READONLY) out->mode &= ~0222ULL;
    out->dev = i.dwVolumeSerialNumber; out->nlink = i.nNumberOfLinks;
    out->ino = ((uint64_t)i.nFileIndexHigh << 32) | i.nFileIndexLow;
    out->size = std.EndOfFile.QuadPart; out->blocks = std.AllocationSize.QuadPart / 512;
    stat_time(times.LastAccessTime, &out->atime_sec, &out->atime_nsec);
    stat_time(times.LastWriteTime, &out->mtime_sec, &out->mtime_nsec);
    stat_time(times.ChangeTime, &out->ctime_sec, &out->ctime_nsec);
    return 0;
}
uint64_t fire_os_fstat(uint64_t fd, FireStat *out) { return out ? stat_handle(borrow(fd), out) : FIRE_OS_ERR_INVALID; }
static uint64_t metadata_handle(uint64_t d, const FireBytes *p, uint64_t f, HANDLE *h) {
    wchar_t *w = path_at(d, p);
    if (!w) return FIRE_OS_ERR_INVALID;
    DWORD attr = FILE_FLAG_BACKUP_SEMANTICS | (f ? FILE_FLAG_OPEN_REPARSE_POINT : 0);
    *h = CreateFileW(w, FILE_READ_ATTRIBUTES, SHARE, NULL, OPEN_EXISTING, attr, NULL);
    DWORD err = GetLastError(); free(w);
    return *h == INVALID_HANDLE_VALUE ? winerr(err) : 0;
}
uint64_t fire_os_fstatat(uint64_t d, const FireBytes *p, FireStat *out, uint64_t f) {
    if (!out || f > FIRE_AT_SYMLINK_NOFOLLOW) return FIRE_OS_ERR_INVALID;
    HANDLE h; uint64_t err = metadata_handle(d, p, f, &h);
    if (err) { *out = (FireStat){0}; return err; }
    return stat_handle(h, out);
}
uint64_t fire_os_realpath(const FireBytes *path, FireByteBuf *dst) {
    if (!dst) return FIRE_OS_ERR_INVALID;
    dst->len = 0;
    HANDLE h; uint64_t err = metadata_handle(FIRE_OS_AT_FDCWD, path, 0, &h);
    if (err) return err;
    wchar_t *w = malloc(32768 * sizeof(*w));
    DWORD len = w ? GetFinalPathNameByHandleW(h, w, 32768, FILE_NAME_NORMALIZED) : 0;
    err = w ? winerr(GetLastError()) : FIRE_OS_ERR_FAILURE;
    CloseHandle(h);
    /* Return the normalized extended path, including its prefix for long and UNC names. */
    if (len) err = len < 32768 && utf8(dst, w, len) ? 0 : FIRE_OS_ERR_INVALID;
    free(w); return err;
}
uint64_t fire_os_faccessat(uint64_t d, const FireBytes *p, uint64_t access) { /* as far as the mode tells */
    FireStat st; uint64_t err = access > 7 ? FIRE_OS_ERR_INVALID : fire_os_fstatat(d, p, &st, 0);
    return err ? err : access & ~(st.mode >> 6) ? FIRE_OS_ERR_DENIED : 0;
}
uint64_t fire_os_lstat(const FireBytes *p, FireStat *out) { return fire_os_fstatat(FIRE_OS_AT_FDCWD, p, out, FIRE_AT_SYMLINK_NOFOLLOW); }
uint64_t fire_os_cpus(void) { DWORD n = GetActiveProcessorCount(ALL_PROCESSOR_GROUPS); return n ? n : 1; }
uint64_t fire_os_now_us(void) { FILETIME t; GetSystemTimePreciseAsFileTime(&t); return (((uint64_t)t.dwHighDateTime << 32) | t.dwLowDateTime) / 10 - 11644473600000000ULL; } /* counts tenths of them from 1601 on */
uint64_t fire_os_clock_ns(void) {
    LARGE_INTEGER ticks, rate;
    if (!QueryPerformanceFrequency(&rate) || rate.QuadPart <= 0 ||
        !QueryPerformanceCounter(&ticks) || ticks.QuadPart < 0) return 0;
    const uint64_t hz = (uint64_t)rate.QuadPart, t = (uint64_t)ticks.QuadPart;
    /* Convert the remainder separately so a long uptime doesn't overflow. */
    return (t / hz) * 1000000000 + (t % hz) * 1000000000 / hz;
}
uint64_t fire_os_now(void) { return fire_os_now_us() / 1000000; }
uint64_t fire_os_isatty(uint64_t fd) {
    HANDLE h = borrow(fd); DWORD mode;
    if (h == INVALID_HANDLE_VALUE) return 0;
    BOOL ok = GetConsoleMode(h, &mode); CloseHandle(h); return !!ok;
}
FireBuffer *fire_os_fdopendir(uint64_t fd) {
    BY_HANDLE_FILE_INFORMATION info;
    AcquireSRWLockExclusive(&lock);
    Slot *s = lookup(fd);
    if (!s || s->buf || !GetFileInformationByHandle(s->h, &info) || !(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {
        ReleaseSRWLockExclusive(&lock); return invalid();
    }
    s->buf = malloc(DIR_BYTES); int ok = s->buf != NULL;
    ReleaseSRWLockExclusive(&lock);
    return ok ? make_pair(DIR_TAG | fd, 0) : failure();
}
FireBuffer *fire_os_opendir(const FireBytes *p) {
    FireBuffer *r = fire_os_open(p, FIRE_O_DIRECTORY, 0);
    if (r->words[1]) return r;
    uint64_t fd = r->words[0];
    r = fire_os_fdopendir(fd);
    if (r->words[1]) fire_os_close(fd);
    return r;
}
FireBuffer *fire_os_dirfd(uint64_t h) {
    AcquireSRWLockShared(&lock);
    Slot *s = lookup(h ^ DIR_TAG); int valid = s && s->buf;
    ReleaseSRWLockShared(&lock); return valid ? make_pair(h ^ DIR_TAG, 0) : invalid();
}
FireBuffer *fire_os_readdir(uint64_t h, FireByteBuf *out) {
    if (!out) return invalid();
    out->len = 0;
    AcquireSRWLockExclusive(&lock);
    Slot *s = lookup(h ^ DIR_TAG);
    if (!s || !s->buf) { ReleaseSRWLockExclusive(&lock); return invalid(); }
    if (!s->next) {
        if (!GetFileInformationByHandleEx(s->h, FileIdBothDirectoryInfo, s->buf, DIR_BYTES)) {
            DWORD err = GetLastError(); ReleaseSRWLockExclusive(&lock);
            return err == ERROR_NO_MORE_FILES ? make_pair(0, 0) : failure();
        }
        s->next = (FILE_ID_BOTH_DIR_INFO *)s->buf;
    }
    FILE_ID_BOTH_DIR_INFO *e = s->next;
    s->next = e->NextEntryOffset ? (FILE_ID_BOTH_DIR_INFO *)((BYTE *)e + e->NextEntryOffset) : NULL;
    uint64_t tag = 1 + kind(e->FileAttributes);
    int ok = utf8(out, e->FileName, e->FileNameLength / sizeof(wchar_t));
    ReleaseSRWLockExclusive(&lock); return ok ? make_pair(tag, 0) : failure();
}
/* Appends all that is left of the open directory fd, which is a stream only for as long as that takes. */
static FireBuffer *dir_batch(uint64_t fd, FireByteBuf *dst, int names) {
    FireBuffer *o = fire_os_fdopendir(fd);
    if (o->words[1]) return o;
    FireByteBuf name = {0}; uint64_t h = DIR_TAG | fd, count = 0, err = 0;
    for (;;) {
        FireBuffer *r = fire_os_readdir(h, &name);
        uint64_t tag = r->words[0]; err = r->words[1];
        if (!tag || err) break;
        if (name.data[0] == '.' && (name.len == 1 || (name.len == 2 && name.data[1] == '.'))) continue;
        FireBytes path = {name.data, name.len}; FireStat st;
        if (!names && fire_os_fstatat(h ^ DIR_TAG, &path, &st, FIRE_AT_SYMLINK_NOFOLLOW)) continue;
        if (!names && st.kind == FIRE_DT_DIR) st.nlink = st.size = 0;
        uint64_t brief = name.len << 8 | (tag - 1), pos = dst->len, bytes = names ? 8 : 64;
        uint64_t full[8] = {0};
        if (!names) memcpy(full, (uint64_t[]){st.kind, st.mode, st.nlink, st.dev, st.ino, st.size, st.blocks, name.len}, 64);
        fire_os_buf_grow(dst, pos + bytes + ((name.len + 7) & ~7ULL));
        memcpy(dst->data + pos, names ? &brief : full, bytes);
        memcpy(dst->data + pos + bytes, name.data, name.len); ++count;
    }
    free(name.data);
    AcquireSRWLockExclusive(&lock);
    Slot *s = lookup(fd);
    if (s) { free(s->buf); s->buf = NULL; s->next = NULL; }
    ReleaseSRWLockExclusive(&lock); return make_pair(err ? 0 : count, err);
}
FireBuffer *fire_os_dir_readbulk(uint64_t fd, FireByteBuf *dst) {
    if (!dst) return invalid();
    dst->len = 0; return dir_batch(fd, dst, 0);
}
FireBuffer *fire_os_dir_readnames(uint64_t fd, FireByteBuf *dst) { return !dst || dst->len % 8 ? invalid() : dir_batch(fd, dst, 1); }
uint64_t fire_os_closedir(uint64_t h) { return finish(h ^ DIR_TAG, 1); }

/* Proc: a handle is PIPE_TAG + fd, and a status 256 times the exit code, as elsewhere. */
#define PIPE_TAG (1ULL << 32)
static wchar_t *command(const FireBytes *c) { /* up to the NUL that has to be there */
    int n = c && c->len && memchr(c->ptr, 0, c->len) ? MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)c->ptr, -1, NULL, 0) : 0;
    wchar_t *w = n > 0 ? malloc(n * sizeof(*w)) : NULL;
    if (w) MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)c->ptr, -1, w, n);
    return w;
}
FireBuffer *fire_os_popen(const FireBytes *cmd, uint64_t out) {
    wchar_t *w = out > 1 ? NULL : command(cmd);
    if (!w) return invalid();
    FILE *f = _wpopen(w, out ? L"wb" : L"rb"); free(w);
    uint64_t fd = f ? take_slot((HANDLE)_get_osfhandle(_fileno(f)), f) : 0;
    if (f && !fd) _pclose(f);
    return fd ? make_pair(PIPE_TAG | fd, 0) : failure();
}
FireBuffer *fire_os_pclose(uint64_t h) {
    AcquireSRWLockExclusive(&lock);
    Slot *s = lookup(h ^ PIPE_TAG); FILE *f = s ? s->pipe : NULL;
    if (f) { s->pipe = NULL; s->h = NULL; s->gen = (s->gen + 1) & 65535; }
    ReleaseSRWLockExclusive(&lock);
    int rc = f ? _pclose(f) : 0;
    return !f ? invalid() : rc == -1 ? failure() : make_pair((uint64_t)(rc & 255) << 8, 0);
}
FireBuffer *fire_os_pipe_write(uint64_t h, const FireBytes *src) {
    AcquireSRWLockShared(&lock);
    Slot *s = lookup(h ^ PIPE_TAG); int valid = s && s->pipe;
    ReleaseSRWLockShared(&lock); return valid ? fire_os_write(h ^ PIPE_TAG, src) : invalid();
}
FireBuffer *fire_os_system(const FireBytes *cmd) {
    wchar_t *w = command(cmd);
    if (!w) return invalid();
    int rc = _wsystem(w); free(w);
    return rc == -1 ? failure() : make_pair((uint64_t)(rc & 255) << 8, 0);
}
/* Not there yet: a program would get one string that it splits itself, and programs do not agree on how. */
FireBuffer *fire_os_run(const FireBytes *argv, uint64_t capture, FireByteBuf *out, FireByteBuf *err) {
    (void)argv; (void)capture; (void)out; (void)err; SetLastError(ERROR_NOT_SUPPORTED); return failure();
}
#endif
