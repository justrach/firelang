# Native Pure-Fire CLI Runtime Specification (Wave 3a)

This document specifies the implemented standalone pure-Fire CLI runtime, compiler support (`bootstrap/`), thin C11 runtime shims ([runtime/os.h](../runtime/os.h), [runtime/os.c](../runtime/os.c), [runtime/float.h](../runtime/float.h), [runtime/float.c](../runtime/float.c)), and `--axioms` trust manifest for migrating `fdu`, `ffd`, `fgrep`, `fjq`, and `fawk` to standalone pure-Fire binaries compiled directly via `./firec build`. No `tools_os.c`, no C `main()`, no `__getdirentries64`, and no external C libraries (such as `cJSON`) are used.

---

## 1. Architecture, Linkage & Standalone Entry Point

1. **Runtime linkage ([bootstrap/link.sh](../bootstrap/link.sh) and [firec](../firec))**:
   - When an object imports any `fire_os_*` (macOS `_fire_os_*`) symbol, `link.sh` (and `--target` cross-linking in `firec`) compiles and links [runtime/os.c](../runtime/os.c) (`-std=c11 -O2 -pthread` on Linux; `-std=c11 -O2` with `-lSystem` on macOS).
   - When an object imports any `fire_f64_*` (macOS `_fire_f64_*`) symbol, `link.sh` (and `firec`) compiles and links [runtime/float.c](../runtime/float.c) (`-std=c11 -O2 -lm` on Linux; `-std=c11 -O2` on macOS).
   - `Io`/`Dir` pair-returning ops return `FireBuffer *` (`[value, error]`, unpacked via `get` and auto-dropped via `fire_heap_drop`), so existing `fire_heap_*` detection automatically links [runtime/heap.c](../runtime/heap.c). Neither `runtime/os.c` nor `runtime/float.c` depends on `heap.c` or each other at link time.
   - On Linux x86-64, a `program` whose undefined symbols are a libc-shaped subset (`write`, `read`, `exit`, `malloc`/`calloc`/`free`, `strlen`, `printf`, … — no `fire_*` / `__gmp`) is linked with `ld -nostdlib -static -e _start` against the syscall runtime assembled by [bootstrap/linux_rt.py](../bootstrap/linux_rt.py). `_start` reads `argc`/`argv` off the stack; allocation is a bump pointer over anonymous `mmap` with LIFO `free`. The image has no `PT_INTERP` and maps neither `libc.so.6` nor `ld-linux`. Programs that import `fire_os_*` / `fire_heap_*` / `fire_f64_*` still take the gcc + allowlisted shim path above.
2. **Process entry & `argv` initialization (`bootstrap/generate.fire`, `bootstrap/xfunction.fire`)**:
   - Global slot `114` tracks whether `[Cli]` (or any `Cli.*` operation) is used in the program.
   - When `cell(114) != 0`, `cgMain` (ARM64) and `xMain` (x86-64) emit a call to `fire_os_init_args(argc, argv)` (`x0`/`x1` on ARM64, `rdi`/`rsi` on SysV x64) as the first call in `_main`.
   - **Standalone CLI entry**: When a checked program defines a 0-argument `main() : u64` (`def` or `partial def`, without `requires` or `throws`, with any valid `uses [...]`) and has **no `#eval`**, `_main` calls `main()` and returns its `u64` result as the process exit status.
   - When `#eval` is present, `_main` runs all `#eval` items and returns `0` (`fire_os_init_args` still runs first if `[Cli]` is used).
   - `Cli.exit(code)` lowers directly to `fire_os_exit(code)` (`fflush(NULL)` + `exit(code & 0xff)`).
3. **Rattle-inspired Trust Manifest (`firec --axioms` / `firec axioms`)**:
   - `firec --axioms FILE.fire` (also `firec axioms FILE.fire [--lib SYM] [--system]`) runs `firec --check`, compiles the object, inspects undefined symbols via `nm -u`, lists declared capabilities, and classifies every imported symbol (`standard: runtime/os.c`, `runtime/float.c`, `runtime/heap.c`, etc. vs `NON-STANDARD`).

---

## 2. Checked Capabilities (`bootstrap/services.fire`, `bootstrap/types.fire`)

Capabilities in `D[15]` (`uses [...]`):

| Bit | Capability | Scope |
|---:|---|---|
| `1`..`64` | `Console.Write`, `Disk.Read`, `Disk.Write`, `Disk.Test`, `Lock`, `Atomic`, `Files.Read` | Existing capabilities |
| `128` | `Cli` | `Cli.argc`, `Cli.arg`, `Cli.argCopy`, `Cli.env`, `Cli.host`, `Cli.exit` |
| `256` | `Io` | `Io.open`, `Io.openat`, `Io.close`, `Io.read`, `Io.pread`, `Io.write`, `Io.mapFile`, `Io.getcwd`, `Io.fstat`, `Io.lstat`, `Io.fstatat`, `Io.isatty` |
| `512` | `Dir` | `Dir.opendir`, `Dir.fdopendir`, `Dir.dirfd`, `Dir.readdir`, `Dir.readbulk`, `Dir.closedir` |

The ambient `#eval` mask in `bootstrap/types.fire` is `16383` (covering `Console.Write` through `Dir` plus PR #28 services), and the proof query buffer is `8 MiB` (`bootstrap/proof.fire`). Pure `Io.*` constants, `ByteBuf` ops, `Stat` ops, `lit(...)`, `Bit.*`/`bit*`/`ctz`, and `Float.*` require no capability.

---

## 3. Reserved Error IDs (`bootstrap/errors.fire`)

| Error ID | Fire Name | C Constant (`runtime/os.h`) | POSIX `errno` / Runtime Mapping |
|---:|---|---|---|
| `9` | `Io.Missing` | `FIRE_OS_ERR_MISSING` | `ENOENT` |
| `10` | `Io.Denied` | `FIRE_OS_ERR_DENIED` | `EACCES`, `EPERM`, `EROFS` |
| `11` | `Io.Invalid` | `FIRE_OS_ERR_INVALID` | `EINVAL`, `EBADF`, `ENAMETOOLONG`, `ENOTDIR`, `EISDIR`, `ELOOP`, `ESPIPE`, `EFAULT`, `ERANGE`, bad flags/fd/offset, embedded NUL |
| `12` | `Io.Failure` | `FIRE_OS_ERR_FAILURE` | `EIO`, `EMFILE`, `ENFILE`, `ENOSPC`, `EPIPE`, `ENOMEM`, `EEXIST`, `EAGAIN`, other `errno` |

**Payload & Tail-Call Lowering**:
- **Value-returning throwing ops (`errPayload = 1`)**: return `FireBuffer *` (`[value, errId]`). `errUnpack` reads `words[0]`, `errDispatch` checks `words[1]`, and ownership auto-drops the temporary pair via `fire_heap_drop`.
- **Status-only throwing ops (`errPayload = 0`)**: return `uint64_t` directly (`0` = ok, `9..12` = error ID) with **zero** heap allocation.
- In `partial def` (and any non-throwing `def`), `let x := try call(...) catch ...; body` drops the transient `[value, errId]` pair immediately at the end of the `try` expression before `body` executes, preserving zero-stack self-tail recursion (`readLoop`, `readdir` loops) without leaking memory.

---

## 4. Exact Constants, Ops & Signatures

### 4.1 Pure `Io.*` and `Cli.*` Constants

Folded at type-checking time to literal `u64` (`op = 1`) nodes (usable in pure functions and contracts without `uses [Io]`):
- `Io.cwd` = `18446744073709551615` (`FIRE_OS_AT_FDCWD`)
- `Io.stdin` = `0`, `Io.stdout` = `1`, `Io.stderr` = `2`
- `Io.O_RDONLY` = `0`, `Io.O_WRONLY` = `1`, `Io.O_RDWR` = `2`
- `Io.O_CREAT` = `4`, `Io.O_EXCL` = `8`, `Io.O_TRUNC` = `16`, `Io.O_APPEND` = `32`
- `Io.O_DIRECTORY` = `64`, `Io.O_NOFOLLOW` = `128`, `Io.O_NONBLOCK` = `256`, `Io.O_CLOEXEC` = `512`
- `Io.AT_SYMLINK_NOFOLLOW` = `1`
- `Cli.LINUX` = `1`, `Cli.DARWIN` = `2`, `Cli.WINDOWS` = `3` (values of `Cli.host()`; `0` is any other host)

### 4.2 `Cli`, `Io`, and `Dir` Service Ops (`100..119`, `128..129`, `148..149`)

| Op ID | Exact Fire Spelling & Signature | Cap | Throws (`try ... catch ...`) | `errPayload` | C Symbol (`runtime/os.h`) |
|---:|---|---|---|---|---|
| `100` | `Cli.argc() : u64` | `Cli` | — | — | `fire_os_argc` |
| `101` | `Cli.arg(i: u64) : ByteBuf` (req `i < Cli.argc()`) | `Cli` | — | — | `fire_os_arg_copy(i, NULL)` |
| `102` | `Cli.argCopy(i: u64, dst: ByteBuf) : ByteBuf` (req `i < Cli.argc()`) | `Cli` | — | — | `fire_os_arg_copy(i, dst)` |
| `103` | `Cli.exit(code: u64) : u64` | `Cli` | — | — | `fire_os_exit` |
| `148` | `Cli.env(name: Bytes, dst: MutByteBuf) : u64` (replaces `dst` with the value; an unset variable is `Io.Missing` and leaves `dst` empty, a set but empty one succeeds; a name that is empty, over 255 bytes, or holds `=` or NUL is `Io.Invalid`) | `Cli` | `Io.Missing, Io.Invalid` | `0` | `fire_os_env` |
| `149` | `Cli.host() : u64` (which kind of system the program runs on; the prover assumes nothing about the result) | `Cli` | — | — | `fire_os_host` |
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
| `129` | `Dir.readbulk(dir: u64, dst: MutByteBuf) : u64` (`0`=EOF, else entry count; 8-byte-aligned 64-byte headers `[kind,mode,nlink,dev,ino,size,blocks,nameLen]` + zero-padded name; macOS uses public `getattrlistbulk(2)` with `fstatat` for `VDIR`/unusual entries; Linux uses `readdir`+`fstatat`) | `Dir` | `Io.Invalid, Io.Failure` | `1` | `fire_os_dir_readbulk` |

### 4.3 Types (`12..15`), `ByteBuf`, `Stat`, and `lit("...")`

Types in `bootstrap/parse.fire`:
- **`12`: `ByteBuf`** — owned affine heap buffer (`FireByteBuf *`: `{ uint8_t *data; uint64_t len; uint64_t cap; uint64_t error; }`). Allowed in **both `def` and `partial def`** as parameters, locals, moves, borrows, and return values. Auto-dropped via `fire_os_buf_free` when still live at scope exit (including unmoved parameters before self-tail jumps!).
- **`13`: `MutByteBuf`** — exclusive mutable borrow (`mutBuf(b)`). May be passed as a call argument or accepted as a function parameter; never stored in `let`, never returned, and forbidden from aliasing any shared or mutable borrow in the same call.
- **`14`: `Stat`** — 8-word (64-byte) stack-local `FireStat` (`dev, ino, mode, nlink, size, blocks, mtime_sec, kind`) created via `statNew()`. Never heap-allocated, cannot be aliased in `let` or returned; may be passed to read-only helpers taking `st: Stat`.
- **`15`: `MutStat`** — exclusive mutable borrow (`mutStat(st)` on a local `Stat`) for `Io.fstat`/`lstat`/`fstatat` or helpers taking `out: MutStat`. Never stored in `let`, never returned, forbidden from aliasing.

Exact `ByteBuf`, `Stat`, and `lit` operations:

| Op ID | Exact Fire Spelling & Signature | Ownership / Proof Requirements | Lowering |
|---:|---|---|---|
| `85` | `byteBuf(n: u64) : ByteBuf` | Allocates zeroed `n` bytes; req `n <= 2^44` | `fire_os_buf_alloc` |
| `86` | `byteBufLen(b: ByteBuf) : u64` | Shared borrow of named `b` | Inline `[b + 8]` (ARM64 + x64) |
| `87` | `byteBufCap(b: ByteBuf) : u64` | Shared borrow of named `b` | Inline `[b + 16]` (ARM64 + x64) |
| `88` | `byteBufGet(b: ByteBuf, i: u64) : u64` | Shared borrow of named `b`; req `i < byteBufLen(b)` | Inline `ldrb` / `movzx` (ARM64 + x64) |
| `89` | `byteBufSet(b: ByteBuf, i: u64, v: u64) : ByteBuf` | Moves `b`, returns `b`; req `i < byteBufLen(b)` | Inline `strb` / `mov byte` (ARM64 + x64) |
| `90` | `byteBufGrow(b: ByteBuf, n: u64) : ByteBuf` | Moves `b`; ensures `len >= n`; req `n <= 2^44` | `fire_os_buf_grow` |
| `91` | `byteBufTrunc(b: ByteBuf, n: u64) : ByteBuf` | Moves `b`; req `n <= byteBufLen(b)`, keeps `cap`/`error` | Inline `[b + 8] = n` (ARM64 + x64) |
| `92` | `byteBufCopy(dst: ByteBuf, dOff: u64, src: Bytes, sOff: u64, n: u64) : ByteBuf` | Moves `dst`, borrows `src`; req in-bounds spans | `fire_os_buf_copy` |
| `93` | `byteBufDrop(b: ByteBuf) : u64` | Consumes `b` explicitly | `fire_os_buf_free` (`munmap` if `error > 0`) |
| `94` | `byteBufSlice(b: ByteBuf, lo: u64, hi: u64) : Bytes` | Shared borrow of named `b`; req `lo <= hi <= byteBufLen(b)` | Stack `{ data + lo, hi - lo }` |
| `95` | `byteBufMut(b: ByteBuf, lo: u64, hi: u64) : MutBytes` | Exclusive mutable borrow of named `b`; req `lo <= hi <= byteBufLen(b)` | Stack `{ data + lo, hi - lo }` |
| `96` | `mutBuf(b: ByteBuf) : MutByteBuf` | Exclusive mutable borrow of named `b` | Passes `b` pointer |
| `97` | `byteBufPush(b: ByteBuf, byte: u64) : ByteBuf` | Moves `b`, appends 1 byte; req `byteBufLen(b) < 2^44` | Inline fast path (`len < cap`), else `fire_os_buf_push` |
| `98` | `statNew() : Stat` | Zero-alloc 64-byte zeroed stack `FireStat` | Stack `memset(0)` + addr |
| `99` | `statDev(st)` .. `statKind(st)` (`Stat -> u64`) | Shared borrow of named `st` (`statDev`, `statIno`, `statMode`, `statNlink`, `statSize`, `statBlocks`, `statMtime`, `statKind`) | Inline `[st + field * 8]` |
| `120` | `byteBufAppend(b: ByteBuf, src: Bytes) : ByteBuf` | Moves `b`, appends `src`; req `byteBufLen(b) + byteLen(src) <= 2^44` | `fire_os_buf_append` |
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

### 4.4 Pure IEEE-754 `Float.*` Operations (`runtime/float.h`, `runtime/float.c`)

All `Float.*` values are `u64` IEEE-754 binary64 bit patterns and require no capability. Hardware-inlined on ARM64 (both `bbEmit` and frame-free `loopExpr`: `fromI64`, `fromU64`, `toI64`, `add`, `sub`, `mul`, `div`, `neg`, `sqrt`, `floor`, `cmp`) and on x64 (`fromI64`, `fromU64`, `toI64`, `add`, `sub`, `mul`, `div`, `neg`, `sqrt`, `floor`, `cmp` via SSE2); remaining ops call `runtime/float.c`. Frame-free ARM64 `loopFloatD` keeps a `Float.*` tree in `d0`–`d7`, fuses `add(mul(a,b), c)` to `FMADD` (`0x1F400000`) and `sub` of a mul to `FMSUB`/`FNMSUB` (`0x1F408000` / `0x1F608000`), and emits 1-source `FNEG`/`FSQRT`/`FRINTM` as `0x1E614000` / `0x1E61C000` / `0x1E654000` (the `Rm` field must stay zero; `0x1E62C000` is unallocated and traps):
- `Float.fromI64(x: u64) : u64`, `Float.fromU64(x: u64) : u64`, `Float.toI64(bits: u64) : u64` (NaN -> `0`, saturates to `[INT64_MIN, INT64_MAX]`)
- `Float.add(a: u64, b: u64) : u64`, `Float.sub(a, b)`, `Float.mul(a, b)`, `Float.div(a, b)`, `Float.mod(a, b)`, `Float.pow(a, b)`
- `Float.neg(a: u64) : u64`, `Float.sqrt(a: u64) : u64`, `Float.floor(a: u64) : u64`
- `Float.cmp(a: u64, b: u64) : u64` — returns `0` (`<`), `1` (`==`), `2` (`>`), or `3` (`NaN`)
- `Float.parse(s: Bytes) : u64` — exact fast path for up to 15 decimal digits with optional sign/whitespace/`.` (no `e`/`E`/`x`/`X`), falling back to `strtod` (`0.0` if non-numeric)
- `Float.format(bits: u64, fmt: Bytes, dst: MutByteBuf) : u64` — appends formatted output into `dst` (at `dst.len`) using a validated single printf float/int specifier (`%[flags][width][.prec][l|ll]{e,E,f,F,g,G,a,A,d,i,u,o,x,X}`) or `%.6g` when `fmt` is empty; returns `0` on success or `1` on invalid format (leaving `dst` unchanged). Forbidden in contracts/theorems.

### 4.5 Wrapping `Bit.*` (`bootstrap/slice.fire`, `bootstrap/loop.fire`)

Checked `+`/`*` must prove they fit in `u64`. Ops `136`–`144` are wrapping/bitwise and require no capability: `Bit.and`/`or`/`xor`/`shl`/`shr`, `ctz`, `Bit.add`/`sub`/`mul`. ARM64 `loopBit`/`cgBitEmit` emit `AND`/`ORR`/`EOR`/`ADD`/`SUB`/`MUL`/`LSLV`/`LSRV`; x64 uses `and`/`or`/`xor`/`add`/`sub`/`imul`/`shl`/`shr`. Immediate shifts below 64 become UBFM. The x64 scalar `IMUL` path uses REX.B so the saved right-hand register is the RM operand.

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

### 4.6 `parFor` Worker Capabilities (`bootstrap/atomics.fire`)

`atomWorker` and `atomFor` accept `(u64, Atomics) -> u64` workers declaring any subset of `[Atomic, Files.Read, Io, Dir]` (bitmask `864`) when the caller holds every capability bit used by the worker.

### 4.7 Generic Frame-Free Loop & NEON Byte Idioms (`bootstrap/loop.fire`, `bootstrap/neon_bytes.fire`)

These optimizations are completely general (zero benchmark-shape matchers):
- **`loopStateBody` & `loopStateHoist`**: Multi-branch frame-free tail-recursive lowering on ARM64 where mutually exclusive `if` arms reuse scratch register `r`, dead-`let` reuse uses conservative `loopUsesRef`, leading non-nat literal `let`s hoist into `x8..x13` before `loopTop`, and loop-invariant read-only `Bytes` data pointers hoist into `r` using globals `213`/`214` (always cleared before returning).
- **Loop instruction improvements**: Deferred non-nat literal self-call args (`loopStage`/`loopCommit`), immediate `bitAnd(x, 2^k - 1)` masks (`1 <= k <= 63`), and unsigned-offset folded `byteGet*`/`byteSet*(s, base + k)` loads/stores (`k % w = 0`, `k / w < 4096`).
- **NEON byte kernels (`bootstrap/neon_bytes.fire`)**: Generic libc-equivalent vectorizers over checked `Bytes`/`MutBytes` tail loops: `nbByteFind` (`memchr`), `nbByteFind2` (two-byte anchor at fixed delta), `nbByteFindEither` (`memchr2`, guarding both `b0 <= 255` and `b1 <= 255` before advancing), `nbByteCopy` (`memcpy`), and `nbByteEqual` (`memcmp`). All leave callee-saved registers (`x18..x30`, `v8..v15`) intact and fall back to the Z3-proved scalar loop.

---

## 5. Z3 SMT Modeling (`bootstrap/bytebuf.fire`, `bootstrap/proof.fire`)

`ByteBuf` is modeled without `(Array ...)` extensionality or `forall` quantifiers using a 3-field BV64 datatype:
```smt2
(declare-datatypes () ((ByteBuf (bb (bblen (_ BitVec 64)) (bbcap (_ BitVec 64)) (bbseq (_ BitVec 64))))))
(declare-fun bbget (ByteBuf (_ BitVec 64)) (_ BitVec 64))
(declare-fun bbget64 (ByteBuf (_ BitVec 64)) (_ BitVec 64))
(declare-fun bbcapsalt ((_ BitVec 64)) (_ BitVec 64))
```
- **Bounds**: Every `ByteBuf` parameter and mutable result satisfies `(bvule (bblen b) (_ bv17592186044416 64))` (`2^44`) and `(bvule (bbcap b) (_ bv17592186044416 64))`. (`bblen <= bbcap` is intentionally **not** assumed because mmap-backed buffers from `Io.mapFile` carry `cap = 0` and `error = size` so inline `byteBufPush` promotes safely on write.)
- **In-place mutation tracking**: `mutBuf(b)`, `byteBufMut(b, ...)`, `byteBufMutBytes(b)`, and `mutStat(st)` advance the variable's SMT binding ID (joining across `if` / short-circuit branches) so Z3 never equates pre-mutation and post-mutation contents or lengths, while `byteBufMut` preserves `bblen` and `bbcap`.
- **I/O & `Cli` post-facts**:
  - `Cli.argc()` maps to constant `fire_argc`; `Cli.arg`/`Cli.argCopy` check `(bvult i fire_argc)`.
  - `Io.read`/`Io.pread` assert `(bvule (select ioN (_ bv0 64)) (wlen dst))`; `Io.write` asserts `(bvule (select ioN (_ bv0 64)) (wlen src))`.
  - `Dir.readdir` asserts `(=> (and (= (select ioN (_ bv1 64)) (_ bv0 64)) (distinct (select ioN (_ bv0 64)) (_ bv0 64))) (bvugt (bblen nameNew) (_ bv0 64)))`.
  - `Dir.readbulk` asserts `(=> (= (select ioN (_ bv1 64)) (_ bv0 64)) (bvule (select ioN (_ bv0 64)) (bvudiv (bblen dstNew) (_ bv64 64))))`.
  - Pair-returning OS ops constrain `(select ioN (_ bv1 64))` to `{0} ∪ errCallCases`.
  - `lit("...")` declares `(declare-const litN Words)` with exact `(wlen litN) = <decoded_len>`.

---

## 6. Example Pure-Fire Standalone CLI

```fire
partial def writeAll(fd: u64, s: Bytes, off: u64) : u64 uses [Io]
  requires off <= byteLen(s)
:=
  if off = byteLen(s) then 0 else
  let n := try Io.write(fd, s)
           catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0;
  if n = 0 || n > byteLen(s) - off then 1 else writeAll(fd, s, off + n)

partial def main() : u64 uses [Cli, Io] :=
  let out := byteBuf(0);
  let out2 := byteBufAppend(out, lit("argc="));
  let f := Float.fromU64(Cli.argc());
  let rc := Float.format(f, lit("%.0f"), mutBuf(out2));
  let out3 := if byteBufLen(out2) < 1048576 then byteBufPush(out2, 10) else out2;
  if rc != 0 then 2 else writeAll(Io.stdout, byteBufBytes(out3), 0)
```
Build & inspect trust manifest:
```sh
./firec build prog.fire -o prog
./firec --axioms prog.fire
```
