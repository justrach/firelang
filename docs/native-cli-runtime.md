# Native Pure-Fire CLI Runtime Specification (Wave 3a)

This document specifies the implemented standalone pure-Fire CLI runtime, compiler support (`bootstrap/`), thin C11 runtime shims ([runtime/os.h](../runtime/os.h), [runtime/os.c](../runtime/os.c), [runtime/float.h](../runtime/float.h), [runtime/float.c](../runtime/float.c)), and `--axioms` trust manifest for migrating `fdu`, `ffd`, `fgrep`, `fjq`, and `fawk` to standalone pure-Fire binaries compiled directly via `./firec build`. No `tools_os.c`, no C `main()`, no `__getdirentries64`, and no external C libraries (such as `cJSON`) are used.

---

## 1. Architecture, Linkage & Standalone Entry Point

1. **Runtime linkage ([bootstrap/link.sh](../bootstrap/link.sh) and [firec](../firec))**:
   - When an object imports any `fire_os_*` (macOS `_fire_os_*`) symbol, `link.sh` (and `--target` cross-linking in `firec`) compiles and links [runtime/os.c](../runtime/os.c) (`-std=c11 -O2 -pthread` on Linux; `-std=c11 -O2` with `-lSystem` on macOS).
   - When an object imports any `fire_f64_*` (macOS `_fire_f64_*`) symbol, `link.sh` (and `firec`) compiles and links [runtime/float.c](../runtime/float.c) (`-std=c11 -O2 -lm` on Linux; `-std=c11 -O2` on macOS).
   - `Io`/`Dir`/`Proc` pair-returning ops return `FireBuffer *` (`[value, error]`, unpacked inline). The pair is one thread-local record that the next `Io`, `Dir` or `Proc` call on the same thread overwrites, so nothing is allocated or freed. Neither `runtime/os.c` nor `runtime/float.c` depends on `heap.c` or each other at link time.
   - On Linux x86-64, a `program` whose undefined symbols are a libc-shaped subset (`write`, `read`, `exit`, `malloc`/`calloc`/`free`, `strlen`, `printf`, … — no `fire_*` / `__gmp`) is linked with `ld -nostdlib -static -e _start` against the syscall runtime assembled by [bootstrap/linux_rt.py](../bootstrap/linux_rt.py). `_start` reads `argc`/`argv` off the stack; allocation is a bump pointer over anonymous `mmap` with LIFO `free`. The image has no `PT_INTERP` and maps neither `libc.so.6` nor `ld-linux`. Programs that import `fire_os_*` / `fire_heap_*` / `fire_f64_*` still take the gcc + allowlisted shim path above.
2. **Process entry & `argv` initialization (`bootstrap/generate.fire`, `bootstrap/xfunction.fire`)**:
   - Global slot `114` tracks whether `[Cli]` (or any `Cli.*` operation) is used in the program.
   - When `cell(114) != 0`, `cgMain` (ARM64) and `xMain` (x86-64) emit a call to `fire_os_init_args(argc, argv)` (`x0`/`x1` on ARM64, `rdi`/`rsi` on SysV x64) as the first call in `_main`.
   - **Standalone CLI entry**: When a checked program defines a 0-argument `main() : u64` (`def` or `partial def`, without `requires` or `throws`, with any valid `uses [...]`) and has **no `#eval`**, `_main` calls `main()` and returns its `u64` result as the process exit status.
   - When `#eval` is present, `_main` runs all `#eval` items and returns `0` (`fire_os_init_args` still runs first if `[Cli]` is used).
   - `Cli.exit(code)` lowers directly to `fire_os_exit(code)` (`fflush(NULL)` + `exit(code & 0xff)`).
3. **Rattle-inspired Trust Manifest (`firec --axioms` / `firec axioms`)**:
   - `firec --axioms FILE.fire` (also `firec axioms FILE.fire [--lib SYM]`) checks the source, compiles the object, inspects undefined symbols via `nm -u`, lists declared capabilities, and classifies every imported symbol (`standard: runtime/os.c`, `runtime/float.c`, `runtime/heap.c`, etc. vs `NON-STANDARD`).
   - On the POSIX driver, `firec build FILE.fire --system --lib SYM -o OUT.o` exports the system entry under `SYM` without linking or running it. This requires an explicit file, symbol and output. `--lib` alone still checks the program. Use `firec axioms FILE.fire --system --lib SYM` to inspect the corresponding native imports. With `--system`, proof is skipped and capabilities are unproved: even an empty import list says nothing about pointer safety. The caller must audit the source and ABI before linking.

---

## 2. Checked Capabilities (`bootstrap/services.fire`, `bootstrap/types.fire`)

Capabilities in `D[15]` (`uses [...]`):

| Bit | Capability | Scope |
|---:|---|---|
| `1`..`64` | `Console.Write`, `Disk.Read`, `Disk.Write`, `Disk.Test`, `Lock`, `Atomic`, `Files.Read` | Existing capabilities |
| `128` | `Cli` | `Cli.argc`, `Cli.arg`, `Cli.argCopy`, `Cli.environ`, `Cli.exit` |
| `256` | `Io` | `Io.open`, `Io.openat`, `Io.close`, `Io.read`, `Io.pread`, `Io.write`, `Io.seek`, `Io.mapFile`, `Io.getcwd`, `Io.realpath`, `Io.chdir`, `Io.fstat`, `Io.lstat`, `Io.fstatat`, `Io.faccessat`, `Io.isatty`, `Io.cpus`, `Io.now`, `Io.nowMicros`, `Io.errno`, `Io.ignoreSigpipe` |
| `512` | `Dir` | `Dir.opendir`, `Dir.fdopendir`, `Dir.dirfd`, `Dir.readdir`, `Dir.readbulk`, `Dir.readnames`, `Dir.closedir` |
| `1024` | `Clock` | `Clock.ns` |
| `16384` | `Proc` | `Proc.popen`, `Proc.pclose`, `Proc.write`, `Proc.system`, `Proc.run` |

The ambient `#eval` mask in `bootstrap/types.fire` is `16383` (covering `Console.Write` through `Dir` plus PR #28 services, not `Proc`: an `#eval` starts no command), and the proof query buffer is `8 MiB` (`bootstrap/proof.fire`). Pure `Io.*` constants, `ByteBuf` ops, `Stat` ops, `lit(...)`, `Bit.*`/`bit*`/`ctz`, and `Float.*` require no capability.

---

## 3. Reserved Error IDs (`bootstrap/errors.fire`)

| Error ID | Fire Name | C Constant (`runtime/os.h`) | POSIX `errno` / Runtime Mapping |
|---:|---|---|---|
| `9` | `Io.Missing` | `FIRE_OS_ERR_MISSING` | `ENOENT` |
| `10` | `Io.Denied` | `FIRE_OS_ERR_DENIED` | `EACCES`, `EPERM`, `EROFS` |
| `11` | `Io.Invalid` | `FIRE_OS_ERR_INVALID` | `EINVAL`, `EBADF`, `ENAMETOOLONG`, `ENOTDIR`, `EISDIR`, `ELOOP`, `ESPIPE`, `EFAULT`, `ERANGE`, bad flags/fd/offset, embedded NUL |
| `12` | `Io.Failure` | `FIRE_OS_ERR_FAILURE` | `EIO`, `EMFILE`, `ENFILE`, `ENOSPC`, `EPIPE`, `ENOMEM`, `EEXIST`, `EAGAIN`, other `errno` |

**Payload & Tail-Call Lowering**:
- **Value-returning throwing ops (`errPayload = 1`)**: return `FireBuffer *` (`[value, errId]`). `errUnpack` reads `words[0]`, `errDispatch` checks `words[1]`. Generated code copies both words right after the call; the pair is thread-local runtime storage, so its drop emits nothing.
- **Status-only throwing ops (`errPayload = 0`)**: return `uint64_t` directly (`0` = ok, `9..12` = error ID) with **zero** heap allocation.
- In `partial def` (and any non-throwing `def`), `let x := try call(...) catch ...; body` binds `x` to the value or to what the handler gives (`catch E then return v` leaves the function instead), and drops the transient `[value, errId]` pair immediately at the end of the `try` expression before `body` executes, preserving zero-stack self-tail recursion (`readLoop`, `readdir` loops) without leaking memory.

---

## 4. Exact Constants, Ops & Signatures

### 4.1 Pure `Io.*` Constants

Folded at type-checking time to literal `u64` (`op = 1`) nodes (usable in pure functions and contracts without `uses [Io]`):
- `Io.cwd` = `18446744073709551615` (`FIRE_OS_AT_FDCWD`)
- `Io.stdin` = `0`, `Io.stdout` = `1`, `Io.stderr` = `2`
- `Io.O_RDONLY` = `0`, `Io.O_WRONLY` = `1`, `Io.O_RDWR` = `2`
- `Io.O_CREAT` = `4`, `Io.O_EXCL` = `8`, `Io.O_TRUNC` = `16`, `Io.O_APPEND` = `32`
- `Io.O_DIRECTORY` = `64`, `Io.O_NOFOLLOW` = `128`, `Io.O_NONBLOCK` = `256`, `Io.O_CLOEXEC` = `512`
- `Io.AT_SYMLINK_NOFOLLOW` = `1`
- `Io.target` = the target this program is compiled for: `0` macos-arm64, `1` linux-x64, `2` windows-x64, `3` macos-x64, `4` linux-arm64, `5` windows-arm64. `linux-x64-v3` is `1` too. For defaults that differ per OS (`fdu`'s block size: 512 bytes on macOS, 1024 with GNU du), decided at build time instead of with a runtime `uname`.

### 4.2 `Cli`, `Io`, `Dir`, `Clock`, and `Proc` Service Ops (`100..119`, `128..129`, `148..149`, `152..153`, `157..168`, `229`)

| Op ID | Exact Fire Spelling & Signature | Cap | Throws (`try ... catch ...`) | `errPayload` | C Symbol (`runtime/os.h`) |
|---:|---|---|---|---|---|
| `149` | `Cli.environ(dst: MutByteBuf) : u64` (appends the environment, each `NAME=value` followed by a NUL, and returns how many there are) | `Cli` | — | — | `fire_os_environ` |
| `229` | `Clock.ns() : u64` (monotonic nanoseconds from an unspecified origin, zero on failure) | `Clock` | — | — | `fire_os_clock_ns` |
| `153` | `Io.now() : u64` (seconds since the epoch) | `Io` | — | — | `fire_os_now` |
| `100` | `Cli.argc() : u64` | `Cli` | — | — | `fire_os_argc` |
| `101` | `Cli.arg(i: u64) : ByteBuf` (req `i < Cli.argc()`) | `Cli` | — | — | `fire_os_arg_copy(i, NULL)` |
| `102` | `Cli.argCopy(i: u64, dst: ByteBuf) : ByteBuf` (req `i < Cli.argc()`) | `Cli` | — | — | `fire_os_arg_copy(i, dst)` |
| `103` | `Cli.exit(code: u64) : u64` | `Cli` | — | — | `fire_os_exit` |
| `104` | `Io.open(path: Bytes, flags: u64, mode: u64) : u64` | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_open` |
| `105` | `Io.openat(dirfd: u64, path: Bytes, flags: u64, mode: u64) : u64` | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_openat` |
| `106` | `Io.close(fd: u64) : u64` | `Io` | `Io.Invalid, Io.Failure` | `0` | `fire_os_close` |
| `107` | `Io.read(fd: u64, dst: MutBytes) : u64` | `Io` | `Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_read` |
| `108` | `Io.pread(fd: u64, dst: MutBytes, off: u64) : u64` | `Io` | `Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_pread` |
| `109` | `Io.write(fd: u64, src: Bytes) : u64` | `Io` | `Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_write` |
| `110` | `Io.fstat(fd: u64, out: MutStat) : u64` | `Io` | `Io.Invalid, Io.Failure` | `0` | `fire_os_fstat` |
| `111` | `Io.lstat(path: Bytes, out: MutStat) : u64` | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `0` | `fire_os_lstat` |
| `112` | `Io.fstatat(dirfd: u64, path: Bytes, out: MutStat, flags: u64) : u64` | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `0` | `fire_os_fstatat` |
| `113` | `Io.isatty(fd: u64) : u64` | `Io` | — | — | `fire_os_isatty` |
| `114` | `Dir.opendir(path: Bytes) : u64` | `Dir` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_opendir` |
| `115` | `Dir.fdopendir(fd: u64) : u64` | `Dir` | `Io.Invalid, Io.Failure` | `1` | `fire_os_fdopendir` |
| `116` | `Dir.dirfd(dir: u64) : u64` | `Dir` | `Io.Invalid` | `1` | `fire_os_dirfd` |
| `117` | `Dir.readdir(dir: u64, name: MutByteBuf) : u64` (`0`=EOF, `1+d_type`=entry) | `Dir` | `Io.Invalid, Io.Failure` | `1` | `fire_os_readdir` |
| `118` | `Dir.closedir(dir: u64) : u64` | `Dir` | `Io.Invalid, Io.Failure` | `0` | `fire_os_closedir` |
| `119` | `Io.getcwd(dst: MutByteBuf) : u64` | `Io` | `Io.Invalid, Io.Failure` | `0` | `fire_os_getcwd` |
| `128` | `Io.mapFile(fd: u64) : ByteBuf` (non-regular -> `Io.Invalid`; 0-byte -> empty heap; else `MAP_PRIVATE` COW mmap with `cap=0, error=size`) | `Io` | `Io.Denied, Io.Invalid, Io.Failure` | `12` | `fire_os_map_file` |
| `129` | `Dir.readbulk(fd: u64, dst: MutByteBuf) : u64` (takes an open directory descriptor, not a `Dir` handle, and replaces what `dst` holds by the next entries; `0`=EOF, else entry count; 8-byte-aligned 64-byte headers `[kind,mode,nlink,dev,ino,size,blocks,nameLen]` + zero-padded name; macOS uses public `getattrlistbulk(2)`, with `fstatat` for mount points, firmlinks and what is no file, link or directory; Linux reads up to 16 KiB with `getdents64` and uses `fstatat` for each name, so callers must keep reading until EOF; the `nlink` of a directory is `0`, and its `size` is the number of its entries plus 1, or `0` if the system does not say; `.` and `..` are left out) | `Dir` | `Io.Invalid, Io.Failure` | `1` | `fire_os_dir_readbulk` |
| `148` | `Dir.readnames(fd: u64, dst: MutByteBuf) : u64` (takes an open directory descriptor, not a `Dir` handle, and appends all of its entries that have not been read yet to `dst`, whose length has to be a multiple of 8; returns their count; each entry is one word `d_type + 256 * nameLen` then the name, zero-padded to 8 bytes; `.` and `..` are left out; `d_type` is `0` where the filesystem does not report it; the descriptor stays open and at its end; on macOS a stream belongs to it from then on, which `Io.close` closes) | `Dir` | `Io.Invalid, Io.Failure` | `1` | `fire_os_dir_readnames` |
| `157` | `Io.faccessat(dirfd: u64, path: Bytes, access: u64) : u64` (`access` is a sum of 4 to read, 2 to write and 1 to run or search; 0 if the effective user may do all of that with what `path` leads to, links followed; `Io.Denied` if not; on Windows it goes by the mode that `Io.fstatat` gives) | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `0` | `fire_os_faccessat` |
| `152` | `Io.cpus() : u64` (processors this process may run on: the affinity mask on Linux, the online count elsewhere; never 0) | `Io` | — | — | `fire_os_cpus` |
| `158` | `Proc.popen(cmd: Bytes, write: u64) : u64` (starts a command and returns the handle of a pipe that gives its output if `write` is 0 and is its input if `write` is 1; anything else is `Io.Invalid`) | `Proc` | `Io.Invalid, Io.Failure` | `1` | `fire_os_popen` |
| `159` | `Proc.pclose(pipe: u64) : u64` (closes the pipe, waits for the command and returns its status) | `Proc` | `Io.Invalid, Io.Failure` | `1` | `fire_os_pclose` |
| `160` | `Proc.write(pipe: u64, src: Bytes) : u64` (`Io.write` to the pipe, except that a command which reads no more is `Io.Failure` instead of a `SIGPIPE` that ends this program) | `Proc` | `Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_pipe_write` |
| `161` | `Proc.system(cmd: Bytes) : u64` (runs a command and returns its status) | `Proc` | `Io.Invalid, Io.Failure` | `1` | `fire_os_system` |
| `162` | `Io.seek(fd: u64, offset: u64, from: u64) : u64` (sets the offset for the next `Io.read` or `Io.write` and returns it, counted from the start of the file; `offset` counts from there if `from` is 0, from the old offset if it is 1, so `Io.seek(fd, 0, 1)` only asks, and from the end if it is 2; with 3 it goes to the first hole at `offset` or behind it, where the end of the file counts as one, and on Windows that is `Io.Invalid`; who shares the open file, like the parent of standard input, shares the offset; a pipe or a terminal has none and is `Io.Invalid`) | `Io` | `Io.Invalid, Io.Failure` | `1` | `fire_os_seek` |
| `163` | `Proc.run(argv: Bytes, capture: u64, out: MutByteBuf, err: MutByteBuf) : u64` (starts a program without a shell, waits for it and returns its status) | `Proc` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `1` | `fire_os_run` |
| `164` | `Io.chdir(path: Bytes) : u64` (changes the current directory of the whole program and returns 0; descriptors of open directories keep theirs) | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `0` | `fire_os_chdir` |
| `165` | `Io.errno() : u64` (the number that the system gave for the last error in this thread, to be asked right after the operation that failed; the numbers differ between systems: 40 is `ELOOP` on Linux and `EMSGSIZE` on macOS) | `Io` | — | — | `fire_os_errno` |
| `166` | `Io.ignoreSigpipe() : u64` (from here on `Io.write` to a pipe that nobody reads is `Io.Failure` instead of a signal that ends the program; returns 0; programs that `Proc.run` starts have the signal as usual, those of `Proc.popen` and `Proc.system` do not) | `Io` | — | — | `fire_os_ignore_sigpipe` |
| `167` | `Io.nowMicros() : u64` (microseconds since the epoch, by the clock of `Io.now`, which can be set back while a program runs) | `Io` | — | — | `fire_os_now_us` |
| `168` | `Io.realpath(path: Bytes, dst: MutByteBuf) : u64` | `Io` | `Io.Missing, Io.Denied, Io.Invalid, Io.Failure` | `0` | `fire_os_realpath` |

For directories, a `Dir.readbulk` size of zero means the count is unknown. Darwin reports an empty directory as one only when the filesystem supplies the full metadata for an ordinary APFS directory with a file ID above two. Fire treats counts as unknown on other filesystems and for synthetic or dataless entries, mount points and firmlinks. [Apple's SMB driver](https://github.com/apple-oss-distributions/SMBClient/blob/main/kernel/smbfs/smbfs_vnops.c#L13540-L13543) can return a zero child count for a populated folder. The [Linux simulation](../bench/check_bulk.py) exercises this case and checks that an absent count stays distinct from an empty directory.

On macOS, a parallel `ffd` worker that has seen an empty directory can request a batch of counts when at least two children need a visit. The packed entries must average at most 64 bytes per directory to visit. The worker excludes the fixed header and sentinel from that calculation. A separate descriptor keeps the original directory stream intact. On wide listings, the worker reuses that descriptor for another batch only if every name in the preceding batch agreed with the listing, at least one descent was saved and there are still names and directories to check.

For broad file size and empty file searches on macOS, `ffd` can also read regular file sizes in batches. It opens a separate descriptor for directories with at least eight entries. Each size has to match a regular file at the same position with the same name in the ordinary listing. If the order changes or a read fails, the remaining entries use individual lookups. Symlinks and directories keep their normal checks. Following links, matching a pattern or extension, and filtering by owner, time or executable status disable this shortcut. As with separate lookups, sizes can change while a directory is being scanned.

Each lookup costs one open. Skipping one descent breaks even and keeps lookups enabled. Skipping two or more lets the worker try once more after a lookup that skips nothing. Two consecutive misses stop lookups until the worker visits another empty directory. A failed open or an empty first batch stops them immediately.

The worker matches names and directory types against that listing. For a confirmed empty directory, it skips only the descent and keeps the original output decision. Missing information or a different enumeration order leaves the remaining children on the ordinary walk. Searches that follow links or report traversal errors use the ordinary walk throughout. `fdu` still opens the directory to check access before using a confirmed empty count to omit its first read. Both walks can miss files created after the filesystem reports that a directory is empty.

For a regular file, `Dir.readbulk` returns the same `size` and `blocks` as `Io.fstatat`. On macOS, `size` counts bytes in the data fork. The allocation in `blocks` includes other forks and uses 512-byte units.

`Io.realpath` follows symbolic links to an existing file or directory. It replaces `dst` with the absolute path, without a terminating NUL. On Windows it returns the normalized extended path in UTF-8. On error it empties `dst`.

**Commands.** `cmd` is the text up to its first NUL, which it has to hold (`lit("sort -n\0")`), else the call is `Io.Invalid`; `/bin/sh` runs it, `cmd.exe` on Windows. A status is that of `waitpid`: 256 times the exit code, or the number of the signal that ended the command, plus 128 if it left a core. The shell reports a command that it cannot find as exit code 127. A pipe handle is `generation << 32 | fd` like that of a directory: `Io.read(pipe % 4294967296, dst)` reads from it, a closed or invented handle is `Io.Invalid`, and so is `Io.close` of its descriptor. The descriptor is not passed on to other commands, so `Proc.pclose` waits for no command but its own. The runtime keeps no output back: what a program has buffered itself it has to write before it starts a command, if the order matters. Workers of `parFor` may use `Proc` if their caller may. On macOS a command that one thread starts with `Proc.popen` or `Proc.system` in the same moment as another thread calls `Proc.popen` can get the pipe of that one, whose `Proc.pclose` then waits for it as well; `Proc.run` has no such moment.

**Programs without a shell.** `argv` of `Proc.run` is the name of the program and its arguments, each with its NUL (`lit("ls\0-l\0a b\0")`); a last one without NUL is `Io.Invalid`. Nothing in them has a meaning to anybody but the program, so every file name arrives as it is. A name without a slash is looked for in `PATH`. With `capture` 0 the program has the input, output and error stream of this one, and `out` and `err` stay as they are. With 1 its input is empty, and what it writes is appended to `out` and `err`; the call returns when nobody can write to them any more, so also not before a background process that it left behind. Any other `capture` is `Io.Invalid`. The status is that of the commands above. A program that cannot be started is an error, `Io.errno()` tells why. Several threads can run one each at the same time, and no program sees the pipes of another. Not there on Windows yet: `Io.Failure`.

### 4.3 Types (`12..15`), `ByteBuf`, `Stat`, and `lit("...")`

Types in `bootstrap/parse.fire`:
- **`12`: `ByteBuf`** — owned affine heap buffer (`FireByteBuf *`: `{ uint8_t *data; uint64_t len; uint64_t cap; uint64_t error; }`). Allowed in **both `def` and `partial def`** as parameters, locals, moves, borrows, and return values. Auto-dropped via `fire_os_buf_free` when still live at scope exit (including unmoved parameters before self-tail jumps!).
- **`13`: `MutByteBuf`** — exclusive mutable borrow (`mutBuf(b)`). May be passed as a call argument or accepted as a function parameter; never stored in `let`, never returned, and forbidden from aliasing any shared or mutable borrow in the same call.
- **`14`: `Stat`** — 14-word (112-byte) stack-local `FireStat` (`dev, ino, mode, nlink, size, blocks, mtime_sec, kind, owner, atime_sec, ctime_sec, atime_nsec, mtime_nsec, ctime_nsec`; `owner` is the user + 2^32 times the group, 0 on Windows) created via `statNew()`. Never heap-allocated, cannot be aliased in `let` or returned; may be passed to read-only helpers taking `st: Stat`.
  `statAtime`, `statMtime` and `statCtime` give the access, modification and metadata-change times as Unix seconds. The `u64` result represents negative times in two’s complement. Each corresponding `Nsec` accessor gives the fractional part in nanoseconds from 0 through 999,999,999. Windows uses the change time from `FILE_BASIC_INFO` and has 100 ns resolution. Rebuild previously compiled objects before linking against this larger `FireStat`.
- **`15`: `MutStat`** — exclusive mutable borrow (`mutStat(st)` on a local `Stat`) for `Io.fstat`/`lstat`/`fstatat` or helpers taking `out: MutStat`. Never stored in `let`, never returned, forbidden from aliasing.

Exact `ByteBuf`, `Stat`, and `lit` operations:

| Op ID | Exact Fire Spelling & Signature | Ownership / Proof Requirements | Lowering |
|---:|---|---|---|
| `85` | `byteBuf(n: u64) : ByteBuf` | Allocates zeroed `n` bytes; no proof duty: above `2^44` bytes the runtime stops the program | `fire_os_buf_alloc` |
| `86` | `byteBufLen(b: ByteBuf) : u64` | Shared borrow of named `b` | Inline `[b + 8]` (ARM64 + x64) |
| `87` | `byteBufCap(b: ByteBuf) : u64` | Shared borrow of named `b`; not in contracts or theorems | Inline `[b + 16]` (ARM64 + x64) |
| `88` | `byteBufGet(b: ByteBuf, i: u64) : u64` | Shared borrow of named `b`; req `i < byteBufLen(b)` | Inline `ldrb` / `movzx` (ARM64 + x64) |
| `89` | `byteBufSet(b: ByteBuf, i: u64, v: u64) : ByteBuf` | Moves `b`, returns `b`; req `i < byteBufLen(b)` | Inline `strb` / `mov byte` (ARM64 + x64) |
| `90` | `byteBufGrow(b: ByteBuf, n: u64) : ByteBuf` | Moves `b`; ensures `len >= n`; no proof duty for `n`, as for `85` | `fire_os_buf_grow` |
| `91` | `byteBufTrunc(b: ByteBuf, n: u64) : ByteBuf` | Moves `b`; req `n <= byteBufLen(b)`, keeps `cap`/`error` | Inline `[b + 8] = n` (ARM64 + x64) |
| `92` | `byteBufCopy(dst: ByteBuf, dOff: u64, src: Bytes, sOff: u64, n: u64) : ByteBuf` | Moves `dst`, borrows `src`; req in-bounds spans. `src` may be `dst` itself, and the spans may overlap | `fire_os_buf_copy` |
| `93` | `byteBufDrop(b: ByteBuf) : u64` | Consumes `b` explicitly | `fire_os_buf_free` (`munmap` if `error > 0`) |
| `94` | `byteBufSlice(b: ByteBuf, lo: u64, hi: u64) : Bytes` | Shared borrow of named `b`; req `lo <= hi <= byteBufLen(b)` | Stack `{ data + lo, hi - lo }` |
| `94` | `byteSlice(s: Bytes, lo: u64, hi: u64) : Bytes` | Part of a named slice; req `lo <= hi <= byteLen(s)`. A loop cannot pass it to itself | Stack `{ ptr + lo, hi - lo }` |
| `95` | `byteBufMut(b: ByteBuf, lo: u64, hi: u64) : MutBytes` | Exclusive mutable borrow of named `b`; req `lo <= hi <= byteBufLen(b)` | Stack `{ data + lo, hi - lo }` |
| `96` | `mutBuf(b: ByteBuf) : MutByteBuf` | Exclusive mutable borrow of named `b` | Passes `b` pointer |
| `97` | `byteBufPush(b: ByteBuf, byte: u64) : ByteBuf` | Moves `b`, appends 1 byte; no proof duty: above `2^44` bytes the runtime stops the program | Inline fast path (`len < cap`), else `fire_os_buf_push` |
| `98` | `statNew() : Stat` | 112-byte zeroed stack `FireStat` | Stack `memset(0)` + addr |
| `99` | `statDev(st)` .. `statCtimeNsec(st)` (`Stat -> u64`) | Shared borrow of named `st` (`statDev`, `statIno`, `statMode`, `statNlink`, `statSize`, `statBlocks`, `statMtime`, `statKind`, `statOwner`, `statAtime`, `statCtime`, `statAtimeNsec`, `statMtimeNsec`, `statCtimeNsec`) | Inline `[st + field * 8]` |
| `120` | `byteBufAppend(b: ByteBuf, src: Bytes) : ByteBuf` | Moves `b`, appends `src`; no proof duty: above `2^44` bytes the runtime stops the program | `fire_os_buf_append` |
| `121` | `byteBufGet64(b: ByteBuf, wordIdx: u64) : u64` | Shared borrow of named `b`; req `wordIdx * 8 + 8 <= byteBufLen(b)` | Inline unaligned `ldr` / `mov` (ARM64 + x64) |
| `122` | `byteBufSet64(b: ByteBuf, wordIdx: u64, val: u64) : ByteBuf` | Moves `b`, writes little-endian u64; req `wordIdx * 8 + 8 <= byteBufLen(b)` | Inline unaligned `str` / `mov` (ARM64 + x64) |
| `123` | `byteBufBytes(b: ByteBuf) : Bytes` | Zero-cost whole-buffer shared borrow of named `b` | Passes `b` pointer directly |
| `124` | `byteBufMutBytes(b: ByteBuf) : MutBytes` | Zero-cost whole-buffer exclusive mutable borrow of named `b` | Passes `b` pointer directly |
| `125` | `mutStat(st: Stat) : MutStat` | Exclusive mutable borrow of named local `st` | Passes `st` pointer |
| `126` | `lit("...") : Bytes` | Zero-alloc static ASCII + `\n`, `\t`, `\r`, `\\`, `\"`, `\0`; exact `byteLen` known to Z3 | Static bytes + stack `{ ptr, len }` |
| `132` | `byteGet64(s: Bytes/MutBytes, byteOff: u64) : u64` | Req `byteLen(s) >= 8 && byteOff <= byteLen(s) - 8` | Inline unaligned 64-bit load (ARM64 `cgInto` + `loopExpr`, x64) |
| `133` | `byteSet64(s: MutBytes, byteOff: u64, val: u64) : u64` | Req `byteLen(s) >= 8 && byteOff <= byteLen(s) - 8` | Inline unaligned 64-bit store (ARM64 `cgInto` + `loopExpr`, x64) |
| `134` | `byteGet32(s: Bytes/MutBytes, byteOff: u64) : u64` | Req `byteLen(s) >= 4 && byteOff <= byteLen(s) - 4` | Inline unaligned 32-bit zero-ext load (ARM64 `cgInto` + `loopExpr`, x64) |
| `135` | `byteSet32(s: MutBytes, byteOff: u64, val: u64) : u64` | Req `byteLen(s) >= 4 && byteOff <= byteLen(s) - 4` | Inline unaligned 32-bit store (ARM64 `cgInto` + `loopExpr`, x64) |
| `154` | `byteEqMask(s: Bytes/MutBytes, i: u64, c: u64) : u64` | Bit `j` set iff `s[i + j] = c`; `c > 255` gives 0; req `byteLen(s) >= 64 && i <= byteLen(s) - 64`; not in contracts or theorems | Inline: x64 four `movdqu`/`pcmpeqb`/`pmovmskb`, shifts and ORs; ARM64 `ld4`, four `cmeq`, four `sri`, `shrn`, `fmov` (`xbMl`, `nbMask`) |
| `155` | `byteLtMask(s: Bytes/MutBytes, i: u64, c: u64) : u64` | Bit `j` set iff `s[i + j] < c`, unsigned; `c > 255` gives all ones; same requirement | The same with `pminub`+`pcmpeqb` and a final `not` on x64, `cmhi` on ARM64 |
| `156` | `byteCount(s: Bytes/MutBytes, i: u64, stop: u64, c: u64) : u64` | How many bytes of `s[i .. stop)` equal `c`; `c > 255` gives 0; req `i <= stop && stop <= byteLen(s)`; the prover knows `result <= stop - i`; not in contracts or theorems | A loop of its own: compare, subtract the masks from byte lanes, `psadbw` / `uaddlv` at least every 63 rounds of four vectors (`xbCt`, `nbCount`) |

### 4.4 Pure IEEE-754 `Float.*` Operations (`runtime/float.h`, `runtime/float.c`)

All `Float.*` values are `u64` IEEE-754 binary64 bit patterns and require no capability. Hardware-inlined on ARM64 (both `bbEmit` and frame-free `loopExpr`: `fromI64`, `fromU64`, `toI64`, `add`, `sub`, `mul`, `div`, `neg`, `sqrt`, `floor`, `cmp`) and on x64 (`fromI64`, `fromU64`, `toI64`, `add`, `sub`, `mul`, `div`, `neg`, `sqrt`, `floor`, `cmp` via SSE2); remaining ops call `runtime/float.c`. Each operation rounds its own result, in loops too, and nothing is fused, so a program gives the same bits on every target. Frame-free ARM64 `loopFloatD` keeps a `Float.*` tree in `d0`–`d7`, and emits 1-source `FNEG`/`FSQRT`/`FRINTM` as `0x1E614000` / `0x1E61C000` / `0x1E654000` (the `Rm` field must stay zero; `0x1E62C000` is unallocated and traps):
- `Float.fromI64(x: u64) : u64`, `Float.fromU64(x: u64) : u64`, `Float.toI64(bits: u64) : u64` (NaN -> `0`, saturates to `[INT64_MIN, INT64_MAX]`)
- `Float.add(a: u64, b: u64) : u64`, `Float.sub(a, b)`, `Float.mul(a, b)`, `Float.div(a, b)`, `Float.mod(a, b)`, `Float.pow(a, b)`
- `Float.neg(a: u64) : u64`, `Float.sqrt(a: u64) : u64`, `Float.floor(a: u64) : u64`
- `Float.cmp(a: u64, b: u64) : u64` — returns `0` (`<`), `1` (`==`), `2` (`>`), or `3` (`NaN`)
- `Float.parse(s: Bytes) : u64` — exact fast path for up to 15 decimal digits with optional sign/whitespace/`.` (no `e`/`E`/`x`/`X`), falling back to `strtod` (`0.0` if non-numeric)
- `Float.format(bits: u64, fmt: Bytes, dst: MutByteBuf) : u64` — appends formatted output into `dst` (at `dst.len`) using a validated single printf float/int specifier (`%[flags][width][.prec][l|ll]{e,E,f,F,g,G,a,A,d,i,u,o,x,X}`) or `%.6g` when `fmt` is empty; returns `0` on success or `1` on invalid format (leaving `dst` unchanged). Forbidden in contracts/theorems.

### 4.5 Wrapping `Bit.*` (`bootstrap/slice.fire`, `bootstrap/loop.fire`)

Checked `+`/`*` must prove they fit in `u64`. Ops `136`–`144` are wrapping/bitwise and require no capability: `Bit.and`/`or`/`xor`/`shl`/`shr`, `ctz`, `Bit.add`/`sub`/`mul`. ARM64 `loopBit` emits `AND`/`ORR`/`EOR`/`ADD`/`SUB`/`MUL`/`LSLV`/`LSRV`; x64 uses `and`/`or`/`xor`/`add`/`sub`/`imul`/`shl`/`shr`. Immediate shifts below 64 become UBFM. The x64 scalar `IMUL` path uses REX.B so the saved right-hand register is the RM operand.

All nine ops are pure (usable in `def`, `partial def`, `requires`, `ensures`, and `theorem`):

| Op ID | Exact Fire Spelling | SMT Semantics | Lowering |
|---:|---|---|---|
| `136` | `bitAnd(a, b)` / `Bit.and(a, b)` | `bvand` | ARM64 `and` (or imm `#(2^k - 1)` in `loopBit`); x64 `and` |
| `137` | `bitOr(a, b)` / `Bit.or(a, b)` | `bvor` | ARM64 `orr`; x64 `or` |
| `138` | `bitXor(a, b)` / `Bit.xor(a, b)` | `bvxor` | ARM64 `eor`; x64 `xor` |
| `139` | `bitShl(a, b)` / `Bit.shl(a, b)` | `bvshl` (Z3 obligation `b < 64`) | ARM64 `ubfm` / `lslv`; x64 `shl` |
| `140` | `bitShr(a, b)` / `Bit.shr(a, b)` | `bvlshr` (Z3 obligation `b < 64`) | ARM64 `ubfm` / `lsrv`; x64 `shr` |
| `141` | `ctz(a)` | 6-step extract-based `fire_ctz` (`0 -> 64`, else `0..63`; global `120`) | ARM64 `rbit`+`clz`; baseline x64 `mov ecx,64; bsf; cmove` (no BMI1) |
| `142` | `bitAdd(a, b)` / `Bit.add(a, b)` | wrapping `bvadd` | ARM64 `add`; x64 `add` |
| `143` | `bitSub(a, b)` / `Bit.sub(a, b)` | wrapping `bvsub` | ARM64 `sub`; x64 `sub` |
| `144` | `bitMul(a, b)` / `Bit.mul(a, b)` | wrapping `bvmul` | ARM64 `mul`; x64 `imul` |

When `cell(120) != 0` (`ctz` used), `smQuery` emits the `fire_ctz` prelude and routes queries to the general BV solver.

### 4.6 Worker Capabilities of `parFor`, `parRows` and `parSum` (`bootstrap/atomics.fire`)

`atomWorker` and `atomFor` accept `(u64, Atomics, shared...) -> u64`, `(u64, MutBytes, shared...) -> u64` and `(u64, shared...) -> u64` workers declaring any subset of `[Atomic, Files.Read, Cli, Io, Dir, Proc]` (bitmask `17376`) when the caller holds every capability bit used by the worker. `parFor(owner, n, worker, threads)` lowers to `fire_heap_for_threads`, which runs exactly `min(threads, n)` lanes on ordinary threads with 8 MiB stacks (never on a dispatch pool or the pool of reused workers, because lanes may block). `Cli.exit` in a worker ends the process without joining the other lanes. `fire_os_exit` waits for the `Io.write` calls that other lanes have begun, because the kernel may cut a write short when the process ends, and holds up later ones. So a lane that waits for a full pipe delays the end, as it would delay the join. Only the first caller gets through (C leaves concurrent calls of `exit` undefined), and its code is the exit status. The command line is read-only, so the other `Cli` operations are safe in workers.

What a worker shares with the others:

- **Words** only through atomic instructions. File descriptors and directory handles are plain `u64` values, so one worker may pass them to another through an atomic word. The runtime checks both at every use: a directory handle is `generation << 32 | fd`, and a closed or invented one is `Io.Invalid`. An `Io.close` on a descriptor that a directory stream owns is `Io.Invalid` too. Using a descriptor after another worker closed it is a logic error, not a memory error: the kernel answers for whatever file has that number now.
- **No `ByteBuf`.** The values after the worker's name are numbers and read-only slices; workers cannot share a `ByteBuf`. Each thread keeps up to eight freed buffers for reuse and releases them when it ends.
- **No runtime lock** on the common path. `runtime/os.c` keeps one slot per descriptor, so opening, reading and closing different directories never contend. Closing a descriptor that no directory stream owns takes no lock and writes nothing that threads share.
- **Standard output.** A single `Io.write` may be split or interleaved by the kernel. Take a lock word around it, as `examples/parallel_walk.fire` does.

### 4.7 Generic Frame-Free Loop & NEON Byte Idioms (`bootstrap/loop.fire`, `bootstrap/neon_bytes.fire`)

These optimizations are completely general (zero benchmark-shape matchers):
- **`lSb2` & `loopStateHoist`**: Multi-branch frame-free tail-recursive lowering on ARM64 where mutually exclusive `if` arms reuse scratch register `r`, dead-`let` reuse uses conservative `loopUsesRef`, leading non-nat literal `let`s hoist into `x8..x13` before `loopTop`, and loop-invariant read-only `Bytes` data pointers hoist into `r` using globals `213`/`214` (always cleared before returning).
- **Loop instruction improvements**: Deferred non-nat literal self-call args (`loopStage`/`loopCommit`), immediate `bitAnd(x, 2^k - 1)` masks (`1 <= k <= 63`), and unsigned-offset folded `byteGet*`/`byteSet*(s, base + k)` loads/stores (`k % w = 0`, `k / w < 4096`).
- **NEON byte kernels (`bootstrap/neon_bytes.fire`)**: Generic libc-equivalent vectorizers over checked `Bytes`/`MutBytes` tail loops: `nbEmitFind` for `byteFind` (`memchr`), `byteFind2` (two bytes `delta` apart, also after a `Bit.or` of both with one literal) and `byteFindEither` (`memchr2`), with every wanted byte guarded by `<= 255`, `nbByteCopy` (`memcpy`), and `nbByteEqual` (`memcmp`). All leave callee-saved registers (`x18..x30`, `v8..v15`) intact and fall back to the Z3-proved scalar loop. On x64, `xbytes.fire` does the same with SSE2, also 64 bytes per step.
- **`linux-x64-v3` (`cell(9)`)**: the same emitters write VEX instructions on 32-byte vectors while `cell(10)` is 1. A scan tests one vector at any address, moves on to a multiple of 32, tests 32 and then 128 bytes per step, and leaves at most 31 positions to the 16-byte code. Each stretch ends with `vzeroupper` (`xbVz`), which keeps the low halves, so values that register loops hold in `XMM0..XMM15` survive; no SSE instruction runs before it. `byteEqual`, `byteCopy` and the fills keep 16-byte vectors. `main` tests the CPU first (`xCpu`): two `CPUID`, one `XGETBV` and one `LZCNT`, then a message and `exit_group(127)` by system calls, which work before any runtime is set up.
- **Byte masks (`byteEqMask`, `byteLtMask`)**: `loopMask` (ARM64) and `xlMask` (x64) keep a mask in the register loop. On x64 the vector with 16 copies of a literal byte is set once before the loop (`xlPF`) while one of `XMM0..XMM4` is free; ARM64 sets it with one `movi`. A byte in a register can be above 255, so three more instructions on x64 and two on ARM64 correct the result. `ctz` stays in the x64 loop too (`xlCtz`: `mov 64; bsf; cmovz`). ARM64 uses `x11` and five vector registers from `v16` up, above the homes of live floats: `d0..d7` can hold float temporaries and a kept compare constant.
- **Byte count (`byteCount`)**: emitted in place by `xbCt` and `nbCount`. It is a loop of its own with six vector registers, so a self-tail loop that contains one is compiled with a frame.

`--reference` and `--lib-reference` use the same mask instructions outside a loop, so `bench/check_byte_masks.py` compares every mode with C.

---

## 5. Z3 SMT Modeling (`bootstrap/bytebuf.fire`, `bootstrap/proof.fire`)

`ByteBuf` is modeled without `(Array ...)` extensionality or `forall` quantifiers. A buffer is its length and a word that stands for its bytes:
```smt2
(declare-datatypes () ((ByteBuf (bb (bblen (_ BitVec 64)) (bbseq (_ BitVec 64))))))
(declare-fun bbcap ((_ BitVec 64)) (_ BitVec 64))
(declare-fun bbmut ((_ BitVec 64) ByteBuf (_ BitVec 64) (_ BitVec 64)) (_ BitVec 64))
(declare-fun bbcat ((_ BitVec 64) ByteBuf Words (_ BitVec 64) (_ BitVec 64) (_ BitVec 64)) (_ BitVec 64))
(declare-fun bbget (ByteBuf (_ BitVec 64)) (_ BitVec 64))
(declare-fun bbget64 (ByteBuf (_ BitVec 64)) (_ BitVec 64))
```
- **Bytes after a write**: `(bbmut OP old x y)` depends on the operation, the old buffer and *both operands*, so buffers that differ only in the stored value stay different. `bbcat` does the same for copies from another slice. Nothing says what a read after a write returns, so Fire cannot prove that a byte just stored is the byte read back.
- **Capacity**: `byteBufCap` depends on what the allocator reuses, so every read is a new unknown, `(bbcap node)`, bounded by `2^44`. It is not usable in contracts and theorems, and a function that reads it is opaque there.
- **Bounds**: Every `ByteBuf` parameter and mutable result satisfies `(bvule (bblen b) (_ bv17592186044416 64))` (`2^44`).
- **In-place mutation tracking**: `mutBuf(b)`, `byteBufMut(b, ...)`, `byteBufMutBytes(b)`, and `mutStat(st)` advance the variable's SMT binding ID (joining across `if` / short-circuit branches) so Z3 never equates pre-mutation and post-mutation contents or lengths, while `byteBufMut` preserves `bblen`.
- **I/O & `Cli` post-facts**:
  - `Cli.argc()` maps to constant `fire_argc`; `Cli.arg`/`Cli.argCopy` check `(bvult i fire_argc)`.
  - `Io.read`/`Io.pread` assert `(bvule (select ioN (_ bv0 64)) (wlen dst))`; `Io.write` and `Proc.write` assert `(bvule (select ioN (_ bv0 64)) (wlen src))`.
  - `Dir.readdir` asserts `(=> (and (= (select ioN (_ bv1 64)) (_ bv0 64)) (distinct (select ioN (_ bv0 64)) (_ bv0 64))) (bvugt (bblen nameNew) (_ bv0 64)))`.
  - `Dir.readbulk` asserts `(=> (= (select ioN (_ bv1 64)) (_ bv0 64)) (bvule (select ioN (_ bv0 64)) (bvudiv (bblen dstNew) (_ bv64 64))))`. `Dir.readnames` asserts the same with a divisor of 8.
  - Pair-returning OS ops constrain `(select ioN (_ bv1 64))` to `{0} ∪ errCallCases`.
  - `lit("...")` declares `(declare-const litN Words)` with exact `(wlen litN) = <decoded_len>`.

---

## 6. Example Pure-Fire Standalone CLI

`examples/stdin.fire` and `examples/lines.fire` are complete programs on top of the standard library (`std/std.fire`), which reads all input, handles partial writes and reports write errors. The same without the library:

```fire
def writeSome(s: Bytes) : u64 uses [Io]
  ensures result <= byteLen(s)
:= try Io.write(Io.stdout, s)
  catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0

partial def writeAll(s: Bytes, at: u64) : u64 uses [Io]
  requires at <= byteLen(s)
:= if at = byteLen(s) then 0
  else
    let n := writeSome(byteSlice(s, at, byteLen(s)));
    if n = 0 then 1 else writeAll(s, at + n)

partial def main() : u64 uses [Cli, Io] :=
  let out := byteBufAppend(byteBuf(0), lit("argc="));
  let rc := Float.format(Float.fromU64(Cli.argc()), lit("%.0f"), mutBuf(out));
  let line := if byteBufLen(out) < 1000 then byteBufPush(out, 10) else out;
  if rc != 0 then 2 else writeAll(byteBufBytes(line), 0)
```
Build & inspect trust manifest:
```sh
./firec build prog.fire -o prog
./firec --axioms prog.fire
```
