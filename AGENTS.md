# AGENTS.md — Engineering, Compiler & Benchmarking Rules for Fire

These rules are mandatory for every agent and contributor working on this repository. They exist to prevent overfitted compiler fast paths, C-driver masquerading, non-comparable benchmarks, and stale repository artifacts.

## 1. No Benchmark-Shape Compiler Matchers
- **Never** add AST matchers, pattern recognizers, or raw machine-code emitters in `bootstrap/` (including `bootstrap/neon_bytes.fire`) specialized for specific application/benchmark functions or data shapes — e.g., 1/2-level compact JSON schemas, fixed-stride uniform CSV/row tiles, fixed-width digit-sum loops, or fixed-length grep needles.
- Compiler optimizations must be **general**: register allocation, bounds-check elimination, generic libc-equivalent byte slice idioms (`byteFind`, `byteFind2`, `byteCopy`, `byteEqual`), or first-class checked SIMD primitives usable by any Fire program.

## 2. Pure Fire Programs, Thin Generic OS Shim Only
- Standalone Fire CLI tools and benchmarked apps must keep `main()`, argument/flag parsing, streaming I/O, directory traversal, error handling, and `parFor` orchestration in **checked Fire** — **not** inside multi-thousand-line C drivers (`examples/tools/core/tools_os.c` pattern).
- **Exact C boundary for compiled binaries:**
  - `bootstrap/seed.c` is the **stage-1 bootstrap seed only**. It is not a runtime for user programs, `hbench` kernels, or drop-in CLIs.
  - The **only** allowed minimal OS / allocator / float shims linked into compiled Fire binaries are `runtime/os.c` (and `runtime/os_win.c` on Windows), `runtime/heap.c`, and `runtime/float.c`.
  - Every other C file (`runtime/sys_*.c`, `runtime/disk.c`, `runtime/http.c`, `examples/tools/core/tools_os.c`, `runtime/tools/linux_sys.c`, …) is out of bounds for `hbench` kernels and for pure drop-in CLIs (`examples/tools/pure/*`).
- Any C runtime shim in `runtime/` that is allowed under the boundary above must strictly wrap thin, generic standard POSIX / Darwin / Windows syscalls (`~<= 400` lines), with:
  - **Zero** tool-specific business logic,
  - **Zero** undocumented or private OS SPIs (no `__getdirentries64`),
  - **Zero** external C libraries (no `cJSON`) masquerading as Fire.

## 3. Path 2 Commitment (Pure-Fire Drop-In CLIs)
- Fire's five core CLI utilities (`fdu`, `ffd`, `fgrep`, `fjq`, `fawk`) have landed as **true standalone pure-Fire drop-in replacements** compiled directly via `fire build` on top of a thin generic OS runtime (`runtime/`), off the transitional `--lib` + `tools_os.c` driver and narrow subset behavior; keep all new and changed CLI work pure Fire.

## 4. True Drop-In CLI Parity — Zero Test-Harness Normalization Hacks
- Any CLI compared against upstream reference tools (`rg`, `fd`, `du`/`gdu`, `jq`, `awk`) or another language's drop-ins (`bgrep`, `bfd`, `bdu`, `bjq`, `bawk`) must accept identical standard flags and syntax and emit **byte-for-byte compatible stdout and exit codes**:
  - `fdu`: tab separator (`<size>\t<path>\n`), directory sizes, hardlink deduplication, standard flags (`-s`, `-k`, `-a`, `-c`, `-d N`, `-b`).
  - `fjq`: `null` on missing keys or out-of-range array indexes (not error exit), documents > 1 MiB, NDJSON streaming, standard filters/flags (`-r`, `-c`, `-e`, `-s`, `-n`, `-S`, `select`, `map`, `length`, `keys`, `type`, `has`, constructors).
  - `fawk`: POSIX awk syntax + float, negative-number, and non-numeric string-to-0 coercion semantics (`-F`, `-v`, `-f`, `BEGIN`/`END`, pattern-action rules, associative arrays, `printf`, string built-ins).
  - `fgrep`: regular expressions + `-F` fixed-string mode, standard flags (`-i`, `-v`, `-w`, `-x`, `-c`, `-l`, `-n`, `-o`, `-q`, `-m`, `-A/-B/-C`, `-r`, `-e`, `--`, stdin `-`), and standard exit codes (`0` match, `1` no match, `2` error).
  - `ffd`: `-H`/`--hidden`, `-I`/`--no-ignore`, `-t f|d|l`, `-e`, `.gitignore` filtering, and regex search.
- **No output-rewriting normalizers** in benchmark or test harnesses (never rewrite `\t` to space or swap `du` for `find + stat + awk`). Sorting unordered parallel file output is the **only** allowed normalization, and only when both compared tools emit unordered output.
- **Required harness for any CLI comparison:** `bench/dropin/test_*.py` (differential stdout/exit parity against the host reference, matched flags, zero custom flags, zero output rewriting) **and** `bench/dropin/bench_normalized.py` (held-out adversarial/non-uniform corpus, `--threads 1` default, cold-cache process timing). Do not publish CLI numbers from any other harness.
- `bench/tools_blood.py` and `bench/scale_blood.py` are **hard-blocked** from benchmark reporting. They rewrite `\t`, use asymmetric flags, and time synthetic uniform fixtures. Running them requires an explicit `--allow-retired-synthetic` flag; never cite their output as a Fire result.

## 5. Matched Concurrency
- Single-file sequential workloads (`awk`, single-file `grep`) **must** be benchmarked **1-thread vs. 1-thread**, unless both tools explicitly accept and run with matched `-j N` worker counts. Never pit an implicit multi-threaded worker fan-out against a single-threaded reference invocation.

## 6. Held-Out, Realistic, Non-Uniform Corpora (Anti-"Invisible Spark" Rule)
- **Never** tune on or publish headline wins from synthetic uniform fixtures (e.g., `sensor,21\nsensor,20\n`, compact single-key JSON arrays, flat uniform-size file trees).
- Every benchmark suite must include **held-out, non-uniform, real-world inputs** (variable-width logs, pretty-printed and mixed-key-order multi-MB JSON/NDJSON, mixed source corpora with short and long literals plus regexes, nested trees with symlinks/hardlinks/`.gitignore`) and differential correctness checks against reference tools.
- **Development vs. held-out corpus split:** Tune **only** on development inputs and publish benchmark numbers **solely** on a separate held-out public corpus where **no process sees the same file twice in a single timed run**.

## 7. Honest Artifact Labeling & Repo Hygiene
- **Never** present portable Go archives (`tools/portable/`) as native Fire benchmark results.
- **Zero assembly in the tree for kernels and drop-ins:** no tracked `.s`, `.S`, or `.asm` files; no inline `__asm__` / `asm(` outside the compiler-barrier in `bench/mojo/driver.c` (and nowhere in `hbench` or `examples/tools/pure/`).
- **Banned from all `hbench` kernels and from pure drop-in CLIs (`examples/tools/pure/*`):** `examples/tools/core/tools_os.c`, `runtime/tools/linux_sys.c`, `.s`/`.S`/`.asm` files, and inline assembly. Matching, formatting, JSON, regex, and parallel dispatch belong in checked Fire.
- Delete dead `.s` and legacy files once verified unused via `git grep`, and keep documentation synchronized with `examples/tools/build.sh` and `bootstrap/build.sh`.

## 8. Compiler Verification Gate
- Every change under `bootstrap/` must satisfy **all** of the following before commit/merge:
  1. Keep `LC_ALL=C sed '/^[[:blank:]]*--/d' bootstrap/*.fire | wc -c` under **512 KiB** (524,288 bytes).
  2. Pass `sh bootstrap/build.sh --seed` with **byte-identical** stage 2 and stage 3 compiler objects.
  3. Pass `bench/check_*.py` (differential, ABI, proof, safety, and `bench/check_audit_policy.py`).
- `python3 -B bench/check_audit_policy.py` is the automated audit of this file: zero tracked assembly, `--axioms` + `nm`/`readelf` disclosure on `hbench` and pure CLIs, allowlisted `fire_os_*` / `fire_heap_*` / `fire_f64_*` + `libc`/`libm` only on benchmarked binaries, and the drop-in / proof-cache / Lean gates when those tools exist. Inconclusive Z3 proofs and frame-size errors must be printed; they must not be swallowed.

## 9. Anti-Weak-Contract / Mutation-Check Rule
- **Never** get a passing `fire check` by weakening `ensures`, strengthening `requires`, deleting `theorem`s, switching total code to `partial def` or `--system`, or otherwise dropping proof coverage unless explicitly requested. If a proof fails, fix the implementation or reconcile the specification explicitly.
- **Mutation check ("invisible spark" discipline):** Verify nontrivial contracts by deliberately breaking the function body (e.g., returning a wrong constant, dropping a boundary guard, or flipping an edge-case branch) — or adding an edge-case `theorem` — and confirming `fire check` rejects the broken version before restoring the fix.

## 10. Trust / Axiom Transparency Rule
- Whenever native C shims (`runtime/` or C drivers) or `--system` / `--system-scalar` / `--lib` code are linked, document every foreign symbol in the trust manifest (`--axioms`: `./firec --axioms FILE.fire`).
- **Every benchmarked binary** (each `hbench` kernel and each pure drop-in CLI) must publish **both**:
  1. `./firec --axioms FILE.fire` (proof mode, capabilities, and every imported symbol classified `standard: runtime/os.c` / `runtime/heap.c` / `runtime/float.c` vs `NON-STANDARD`), **and**
  2. Linked-symbol + `DT_NEEDED` disclosure via `nm` and `readelf -d` (or `otool -L` on Darwin): zero `fire_tools_*` symbols; Fire runtime symbols restricted to allowlisted `fire_os_*` / `fire_heap_*` / `fire_f64_*`; shared libraries restricted to `libc` / `libm` (plus the dynamic loader).
- **Never** present unverified C/FFI code, C-hosted `--lib` drivers, or `--system` binaries as formally proved Fire; explicitly distinguish proof-checked Fire functions from unproved foreign axioms.

## 11. Canonical Microbenchmark Suite (`hbench`)
- The canonical compiler/runtime benchmark target is upstream [hlangdev/hbench](https://github.com/hlangdev/hbench): **20 kernels** (`01_sieve` … `20_mt_binary_trees`), **1 warmup + 5 timed cold processes**, and **exact `RESULT=` parity** against the host C baseline before any timing is recorded.
- This checkout currently ports kernels `01`–`05` under `bench/hbench/` with `bench/check_hbench.py` (`RESULT=` parity) and `bench/hbench/run.py` (cold-process wall time). Additional kernels must follow the same protocol: pure Fire, no `tools_os.c`, no inline assembly, allowlisted shims only, matched concurrency, and `RESULT=` equality before numbers.
- `hbench` numbers are microkernel compiler/runtime hill-climbs. They are **not** drop-in CLI results and do not substitute for `bench/dropin/`.

## 12. Retired Synthetic Harnesses
- `bench/tools_blood.py` and `bench/scale_blood.py` (and `bench/tools_blood.md`) are retired historical experiments. They are **not** apples-to-apples: tab-rewriting normalizers, asymmetric flags, unmatched thread fan-out, C-driver CLIs, and synthetic uniform fixtures.
- Both scripts refuse to run unless invoked with `--allow-retired-synthetic`. Do not wire them into CI, `check_*.py`, or published scoreboards.

## 13. Formal Compiler-Pass Soundness & Rattle-Style Refinement Discipline
- Every new compiler optimization pass under `bootstrap/` must state its soundness invariant and back it with:
  1. A machine-checked Lean 4 soundness theorem **and** a negative counterexample theorem in `proofs/*.lean`, audited via `Lean.collectAxioms` to depend only on `{propext, Classical.choice, Quot.sound}` (zero `sorry`, `admit`, or custom `axiom` declarations).
  2. Differential and mutation regression tests in `bench/check_*.py` covering ARM64 and x86-64.
- `python3 -B bench/check_audit_policy.py --lean-only --require-lean` is mandatory whenever `bootstrap/` or `proofs/` changes (enforced by `.github/workflows/proofs.yml`).
- **Honest TCB boundary** (modeled after `anthropics/rattle/rattle/docs/THREAT_MODEL.md`): clearly distinguish model-level Lean 4 proofs of pass invariants in `proofs/*.lean` from full machine-checked compilation of `bootstrap/*.fire`, and document how `--linux-x64` outputs relate to `anthropics/rattle`'s Apache-2.0 `x86-model` (see `docs/formal-compiler-proofs.md`).
