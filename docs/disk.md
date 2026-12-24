# Native storage: word slots and named byte files

`runtime/disk.c` stores one unsigned 64-bit word per slot (0 through 255)
and variable-length byte files by name. The two namespaces are disjoint.
With `FIRE_DISK_DIR` **unset**, the process starts with empty, private memory
storage. To use real files, set `FIRE_DISK_DIR` to an existing, trusted,
private directory. Even an empty or invalid setting selects real I/O: errors
never fall back to memory. The environment is consulted on each operation;
do not mutate it concurrently with runtime calls.

## Using the service from Fire

```fire
def save(v: u64) : u64 uses [Disk.Write, Lock]
  throws [Disk.Full, Disk.Interrupted, Disk.Failure] :=
  with lock(0) do try Disk.save(0, v)

#eval try save(42) catch Disk.Full then 1 catch Disk.Interrupted then 2 catch Disk.Failure then 3
#eval Disk.read(0)
```

`Disk.read(slot)` requires `Disk.Read`; `Disk.save(slot, value)` requires `Disk.Write` and returns zero on success. `Disk.fault(point)` requires `Disk.Test` and arms the next save, write or removal. The compiler checks transitive effects and treats separate I/O calls as independent unknown values, even with identical arguments. A helper that handles an error can return a different value from this example; a caller cannot silently discard a possible error. See [checked errors](language.md#checked-errors-and-scoped-cleanup).

For a whole file, pass a `View` of the name and data, with **one `u64` per
byte**. Names are not paths or NUL-terminated strings. The following writes
12 bytes, reads a new owned `Buffer` and removes the file. See the runnable
[round trip](../examples/files.fire); run it with `FIRE_DISK_DIR` unset or
in a disposable store because it replaces `draft.txt`.

```fire
def roundTrip() : u64 uses [Disk.Read, Disk.Write]
  throws [Disk.Full, Disk.Interrupted, Disk.Failure, Disk.Missing] :=
  let name := bytes("draft.txt");
  let data := bytes("hello, world");
  let written := try Disk.write(borrow(name), borrow(data));
  let copy := try Disk.load(borrow(name));
  let removed := try Disk.remove(borrow(name));
  len(copy)
```

- `Disk.write(name, data)` and `Disk.remove(name)` require `Disk.Write`.
  `Disk.load(name)` requires `Disk.Read`. The file content can be empty or
  contain arbitrary bytes, including `0` and `255`. Larger words fail with
  `Disk.Failure`, rather than being truncated. An empty file loads successfully;
  loading or removing an absent file reports `Disk.Missing`.
- A name is **1–255 ASCII bytes**: letters, digits, `_`, `-` and `.` only,
  with no leading `.`. All `fire-*.word` spellings are reserved, ignoring
  ASCII case. Invalid names report `Disk.Failure`. The in-memory store is
  case-sensitive; avoid names differing only by case for portability to
  case-insensitive filesystems.

Run `env -u FIRE_DISK_DIR ./fire run examples/crash_recovery.fire` on macOS or Linux. `simulate(10000) = 0` means all trials passed. The example checks the actual in-memory backend against a [Fire model](../examples/crash_recovery.fire) whose theorems cover arbitrary old, new and torn words. The example deliberately writes slot 0; never run the fault campaign against persistent data.

## Native ABI

Slot, lock and fault arguments and results are C `uint64_t`. Named files
use the `FireBuffer` layout from `runtime/heap.h`:

```c
uint64_t fire_disk_write(const FireBuffer *name, const FireBuffer *bytes);
FireBuffer *fire_disk_load(const FireBuffer *name);
uint64_t fire_disk_remove(const FireBuffer *name);
```

Inputs are borrowed only for the call. `write` uses the same status codes as
`save` below. `remove` returns `0`, `2`, `3` or `4` (`Disk.Missing`). `load`
returns a fresh allocation on every path: `error == 0` with `length` words
of data, or `length == 0` with `error` set to `2`, `3` or `4`. The C caller
must free either result. A missing storage directory is `Disk.Failure`, not
`Disk.Missing`. Failure to allocate even an empty error result is fatal.

- `fire_disk_save(slot, value)` returns `0` on success, `1` (`Disk.Full`)
  for `ENOSPC` or `EDQUOT`, `2` (`Disk.Interrupted`) for `EINTR` or a
  simulated crash, and `3` (`Disk.Failure`) for other errors, including an
  invalid slot or a write making no progress. **An error does not imply a
  rollback.** A real save can fail after rename; read back before retrying
  a non-idempotent update.
- `fire_disk_read(slot)` returns the word or zero for an absent slot. There
  is no distinction between absent and saved zero. Invalid slots, a missing
  directory, malformed files and other read errors terminate the process
  instead of masquerading as empty state.
- `fire_disk_lock(slot)` and `fire_disk_unlock(slot)` return zero. Reads and
  saves take the same recursive, per-slot process mutex. An outer scope can
  safely enclose a read/modify/save or another scope on the same slot. Balance
  each lock on the same thread and acquire distinct slots in a consistent
  order to avoid deadlock. Bad slots or mutex errors are fatal. These locks
  do **not** protect a sequence of operations from other processes.
- `fire_disk_fault(point)` returns zero. It replaces the process-wide arm
  for the next mutation (including an invalid one); reads and loads do not
  consume it. Use `0` to disarm. Points 19–999 and nonzero faults with a real
  backend are fatal, even if the backend changes between arming and mutating.
  For deterministic tests avoid competing mutations while a fault is armed.

## Deterministic recovery cases

Start with saved `old`, arm one point and attempt to save `new`. The next
read has the following result if no other writer intervenes. For an initially
missing slot, `old` means zero. For a named file, `old` means the previous
complete contents or `Disk.Missing` if the file did not exist.

| Point | Cut or injected error | Save/write code | Read/load |
| --- | --- | --- | --- |
| 0 | No fault | 0 | new |
| 1 | Empty temp, before first byte | 2 | old |
| 2–8 | After exactly `point - 1` bytes | 2 | old |
| 9 | After eight bytes (a whole word), before file sync | 2 | old |
| 10 | File synced, before close | 2 | old |
| 11 | Closed, before rename | 2 | old |
| 12 | Renamed, directory not synced; rename lost | 2 | old |
| 13 | Renamed, directory not synced; rename persisted early | 2 | new |
| 14 | Directory synced, before success reaches the caller | 2 | new |
| 15 | `ENOSPC` on the write following four bytes | 1 | old |
| 16 | `EIO` at file sync | 3 | old |
| 17 | `EIO` at directory sync, rename persisted early | 3 | new |
| 18 | First write returns zero bytes | 3 | old |
| `1000 + offset` | After exactly `offset` bytes, before file sync | 2 | old |

To cover **every prefix**, iterate `offset` from `0` through `len(data)`
inclusive. For example `Disk.fault(1012)` cuts a 12-byte write after the
last byte, before sync. An offset past the end fails the mutation with
`Disk.Failure` without publishing anything. For short files, legacy points
1–9 stop at EOF at the latest; 15 and 18 still report their errors even for
an empty file.

On removal of an existing file, 1–11 interrupt before unlink. Cases 12–14
and 17 model directory durability exactly as above, with `new` meaning
`Disk.Missing`. Write-only errors (15, 16, 18) and byte-offset faults return
`Disk.Failure` without removing the file. Faults do not model read failures.

A recovery check can enumerate 1–14 and require `Disk.Interrupted` and
`read == (point <= 12 ? old : new)`, then perform another unarmed save.
Use values that differ at every byte to detect a torn word. Cases 15–18 are
I/O errors, not power cuts. The memory writer accepts **one byte at a time**
through the same loop used for real writes. Unsynced bytes and the synced temp
live only during a write. Rename changes the visible binding; directory sync
makes it durable. A simulated crash discards volatile state and recovers the
durable binding before returning. This tests one mutation at a time, not
physical media, multi-file transactions or arbitrary kernel failures.

## File protocol and limits

On macOS and Linux, writers open the directory, take a directory `flock`,
create a temp exclusively (mode `0600`, subject to umask), retry short writes,
`fsync` the file, close it, atomically rename it, `fsync` the directory and
close the directory. A slot `N` uses `.fire-N.tmp` and `fire-N.word` (eight
little-endian bytes). All named writes share `.fire-file.tmp` under the lock
and publish the exact byte sequence at the requested leaf, with no header.
Removals unlink under the same writer lock and sync the directory. **An error
can follow a committed rename or unlink.** Inspect state before retrying.

Loads take a shared directory lock and read only the published file. The
memory backend serializes named operations with one mutex. Neither backend
makes a sequence of named calls atomic. The slot locks are separate.

A pre-rename failure attempts to remove the temp. After failed cleanup or
process death, the next writer using that temp reclaims it under the lock.
The runtime rejects symlinks, multiply linked files and special files as
named targets or temps. It does not follow a final directory symlink. Use
an existing trusted, private directory and trusted parent paths, never a
directory shared with untrusted writers. Keep unrelated files out: any
permitted leaf can be replaced or removed. This requires a local filesystem
supporting advisory locks, atomic same-directory rename and directory
`fsync`. POSIX sync does not guarantee survival of every hardware power loss.

Run the native checks independently of the compiler. They cover every cut
of a 4,097-byte memory write, real file-size limits at each short-write
boundary of a 33-byte payload, and recovery from each abandoned temp prefix
including the complete payload. See also the [real process-exit checks](native.md#named-files-and-recovery)
for the single-slot model.

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror -pthread runtime/disk.c bench/check_disk.c -o /tmp/check_disk
/tmp/check_disk
```
