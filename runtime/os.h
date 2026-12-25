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

#endif
