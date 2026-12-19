# Five Fire utilities and a source navigator

## Download the five standalone tools

Choose a `fire-tools` archive from the [release assets](https://github.com/justrach/firelang/releases) or the [Fire downloads workflow](../../.github/workflows/downloads.yml). Each contains **`fgrep`, `ffd`, `fdu`, `fjq` and `fawk`**. Pick `x64` for Intel/AMD x86-64 or `arm64` for Apple Silicon and other 64-bit ARM machines.

| OS | Archive (replace `VERSION` and `CPU`) |
|---|---|
| Linux | `fire-tools-VERSION-linux-CPU.tar.gz` |
| macOS | `fire-tools-VERSION-macos-CPU.tar.gz` |
| Windows | `fire-tools-VERSION-windows-CPU.zip` |

Compare the archive's SHA-256 with the entry in a trusted release `SHA256SUMS` before extracting it. Use `sha256sum FILE` on Linux, `shasum -a 256 FILE` on macOS or `Get-FileHash FILE -Algorithm SHA256` in PowerShell. Each archive unpacks to one directory named after the archive without its extension, containing five independent binaries (`.exe` on Windows), `VERSION`, `LICENSE`, an optional dependency notice (`LICENSE-Go.txt` on non-native Go kits) and a second `SHA256SUMS` for the contents. Run the tools in place or copy just the commands you need. Use explicit paths if your system already has an `fgrep`.

```sh
# Linux x64 portable Go kit example, from the directory containing the verified download
tar -xzf fire-tools-0.1.0-linux-x64.tar.gz
printf 'ring,17\nstride,25\n' | ./fire-tools-0.1.0-linux-x64/fawk -F , 'sum($2)'  # 42 (Go kit; native Fire uses POSIX '{s+=$2} END {print s}')
```

```powershell
# Windows x64 example
Expand-Archive .\fire-tools-0.1.0-windows-x64.zip -DestinationPath .
'{"items":[{"name":"ring"}]}' | .\fire-tools-0.1.0-windows-x64\fjq.exe -r '.items[].name'
```

The release workflow builds the Apple Silicon macOS kit from the standalone checked pure-Fire drop-in CLIs (`examples/tools/pure/*.fire`) compiled directly via `./firec build --release` on thin generic C11 shims (`runtime/os.c`, `runtime/float.c`, `runtime/heap.c`; no `tools_os.c`, no `--lib`, no `--system`). The other five targets use separate [portable Go implementations](../../tools/portable). Releases through 0.0.3.2 used Go for all six. No Fire, Go or external C JSON installation is needed to run either kit. Native pure-Fire `fjq` returns `null` on missing keys or out-of-range array indices, streams NDJSON, handles documents >1 MiB, and keeps exact JSON number tokens for serialization while checking IEEE-754 double overflow bounds; the portable Go `fjq` still reflects the older subset (`sum($2)` in Go `fawk`, exit 2 on missing keys in Go `fjq`, 1 MiB limit, double precision). Windows paths use native separators; the Go walkers skip reparse points, including junctions. `fnav` and the compiler's `tools.*` operations are not part of either kit.

### Build or test the archives

With a local Go 1.24+ toolchain and Python 3.9+ (standard libraries only), run from the repository root:

```sh
./tools/package_tools.sh dist/portable-tools --macos-arm64 go
(cd dist/portable-tools && shasum -a 256 -c SHA256SUMS)  # or sha256sum -c SHA256SUMS
```

On Windows, use `py -3 -I tools/portable/package.py dist/portable-tools`. Go builds run offline with cgo disabled. The packager requires a **new** output directory and writes six archives, `VERSION` and `SHA256SUMS`.

On Apple Silicon, the default is `--macos-arm64 fire`. Install the compiler dependencies and Xcode command line tools, then run `sh bootstrap/build.sh --seed` and `sh tools/package_tools.sh dist/utilities --macos-arm64 fire`. The native binaries target the build host's macOS major version. Other hosts default to Go and cannot request the Fire build.

To compare extracted kits, run `python3 bench/scale_tools.py OLD_DIR NEW_DIR`. It checks the answers on 100 MB and 1 GB inputs, a 100,000-file tree and a JSON document just under the 1 MiB limit. Use `--quick` for smaller fixtures. With limited disk space, `--stream-largest` pipes ten copies of the smaller text file through `cat` for the larger run. The reported pipe times include the producer and are not regular-file read times.

After extracting the archive for your machine, run `python3 -I tools/portable/smoke.py EXTRACTED_DIR` (or `py -3 -I` on Windows) to check its manifest and exercise all five tools. For the native pure-Fire drop-in kit on Unix, run `python3 -B bench/dropin/test_<tool>.py EXTRACTED_DIR/<tool>` for `fdu`, `ffd`, `fgrep`, `fjq`, and `fawk` (see [`bench/dropin/README.md`](../../bench/dropin/README.md)).

For x64 Linux or Windows guest checks, [the Daytona runner](../../tools/daytona_tools.py) takes the archives in `dist/portable-tools`, verifies the checksums, and sends only the five executables and synthetic fixtures to private, network-blocked sandboxes. It checks for sandbox destruction and writes a sanitized report to `.fire-build/portable-tools/daytona.json`. This is optional and may incur compute charges. Use the hidden terminal prompt or `DAYTONA_API_KEY`, never a key in the command line. Omit `--os windows` to run both guests.

```sh
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' python -I -B tools/daytona_tools.py --os windows
```

### Measure the portable tools

See the [head-to-head benchmark and reproduction commands](../../bench/tool_arena.md) for the standalone binaries, native Fire, Blood, standard CLI tools and indexed FSearch. The newer portable `fgrep -c` uses up to ten workers on a single large regular file, splits only after newlines and falls back to streaming if it cannot read stable, complete sections.

On a POSIX host, compare two or more **extracted** kits of the same architecture with `python3 -B bench/climb_tools.py OLD_DIR CANDIDATE_DIR --rounds 12`. The [runner](../../bench/climb_tools.py) alternates launch order, discards two warmups, checks output and requires a 3% reduction in median time to replace the incumbent per tool. Only the final choice is compared against the baseline on separate workloads. No system reference programs or downloads are required.

`fdu` uses up to four lanes for unrestricted top-level batches; workspace walks remain serial. On Unix, `ffd` uses the faster directory-entry path only with Go 1.26.3 or newer.

## Native Fire build and command reference

Build all five standalone pure-Fire drop-in CLIs (`fgrep`, `ffd`, `fdu`, `fjq`, `fawk`) plus `fnav` on Apple Silicon (with macOS Command Line Tools) or Linux (`x86_64` / `aarch64`) using the bootstrapped compiler (zero `tools_os.c`, zero `--lib`, zero `--system` for the five CLIs, no external JSON C library). From the repository root:

```sh
./examples/tools/build.sh
t=.fire-build/tools
"$t/fgrep" -n -F requires examples/ring.fire
"$t/fgrep" -E 'requires|ensures' examples/ring.fire
"$t/ffd" -e fire examples
"$t/fdu" -s -k examples/tools
"$t/fjq" -r '.items[].name' examples/tools/sample.json          # ring, then stride
"$t/fjq" -r '.missing' examples/tools/sample.json              # null
"$t/fawk" -F , '{s+=$2} END {print s}' examples/tools/sample.csv  # 42
"$t/fnav" around harness capture
"$t/fnav" callpath harness 'agentLoop procWait'
"$t/fnav" context bootstrap parse
./firec code --demo-tools  # all six through the offline agent
```

To cross-build static musl Linux binaries of the five pure-Fire CLIs (`aarch64` or `x86_64`, requires `zig`):

```sh
FIRE_LINUX_ARCH=aarch64 ./examples/tools/build_linux.sh  # or FIRE_LINUX_ARCH=x86_64
```

Both `examples/tools/build.sh` and `examples/tools/build_linux.sh` invoke `./firec build --release [--target linux-arm64|linux-x64] examples/tools/pure/<tool>.fire -o "$out/<tool>"` in parallel for `fgrep`, `ffd`, `fdu`, `fjq`, and `fawk` on top of the thin generic C11 shims in `runtime/os.c` (403 lines; `runtime/os.h` 134 lines), `runtime/float.c` (152 lines; `runtime/float.h` 24 lines), and `runtime/heap.c` (220 lines). Stripped `bootstrap/*.fire` size is **457,068 bytes** (`< 524,288` B; stage 2 and stage 3 compiler objects are byte-identical under `sh bootstrap/build.sh --seed`). `examples/tools/build.sh` also builds `fnav` separately in `--system` mode (using `harness/base.fire`, `runtime/tools/sys_*.fire`, `fault.fire`, `tree.fire`, and `nav/*.fire`, plus `runtime/tools/linux_sys.c` on Linux); `build_linux.sh` builds only the five pure-Fire CLIs (both `linux-arm64` and `linux-x64` cross-builds verified for all 5 CLIs).

- `fgrep` (`examples/tools/pure/fgrep.fire`, 170,567 bytes): ERE regular expressions (`-E`/default) and `-F` fixed-string matching, `-i`, `-v`, `-w`, `-x`, `-c`, `-l`, `-n`, `-o`, `-q`, `-m`, `-A`/`-B`/`-C`, `-r`, `-e`, `--`, stdin `-`, and exit codes `0` (match), `1` (no match), `2` (error).
- `ffd` (`examples/tools/pure/ffd.fire`, 160,286 bytes): regex search (plus `-F`/`-g`), `-H`/`--hidden`, `-I`/`--no-ignore`, `-t f|d|l`, `-e`, `-i`/`-s`/smart-case, `-d N`, `-p`, and `.gitignore` filtering with negation.
- `fdu` (`examples/tools/pure/fdu.fire`, 32,415 bytes): tab-separated `<size>\t<path>\n` output, directory totals, cross-directory hardlink inode deduplication, `-s`, `-k`, `-a`, `-c`, `-d N`, and GNU-compatible `-b` apparent bytes.
- `fjq` (`examples/tools/pure/fjq.fire`, 257,613 bytes): returns `null` on missing keys or out-of-range array indices (not exit 2), handles documents > 1 MiB, streams NDJSON, and supports `-r`, `-c`, `-e`, `-s`, `-n`, `-S`, `|`, `,`, `select`, `map`, `length`, `keys`, `type`, `has`, and `{}`/`[]` constructors.
- `fawk` (`examples/tools/pure/fawk.fire`, 261,372 bytes): POSIX awk syntax with float, negative-number, and non-numeric string-to-0 coercion semantics, `-F`, `-v`, `-f`, `BEGIN`/`END`, pattern-action rules, associative arrays, `if`/`else`/`while`/`for`, `print`/`printf`, and string built-ins (`length`, `substr`, `split`, `sub`, `gsub`).
- `fnav ACTION DIR QUERY` (native `build.sh` only, `--system`) builds a fresh in-memory index of `.fire` declarations and same-line calls, ignoring strings and `--` comments. `around` shows matching declarations and callers, one location per caller (32 results). `callpath` finds a shortest path between unambiguous names. `context` ranks up to eight matching declarations and their callers by identifier fragment. `status` accepts an empty query. This is lexical navigation, not type resolution. Duplicate names are left out of the graph, so choose a narrower directory when needed.

See [Fire Code](../../README.md#fire-code--a-terminal-coding-agent-in-fire) for the ranking experiment and approval rules.

## Call the tools in a Fire program

With the native compiler on Apple Silicon or Linux (`x86_64` / `aarch64`), run `./bootstrap/build.sh --seed` once after updating the checkout. Try `./fire run examples/tools/use.fire` from the repository root. Each top-level evaluation prints its result in source order. You can build a standalone executable with `./fire build examples/tools/use.fire -o /tmp/fire-tools-demo`.

```fire
#eval tools.sumColumn("rows.txt", 3)
#eval tools.sumCsv("examples/tools/sample.csv", 2)
#eval tools.countLines("examples/tools/sample.csv", "ring")
#eval tools.findFiles("examples/tools", "sample.")
#eval tools.fileBytes("examples/tools/nav")
#eval tools.selectJson("examples/tools/sample.json", ".items[].name")
```

The first line sums the third whitespace-separated field. To reproduce the film's [million-row example](million.fire) without writing into your project, run this from the checkout root.

```sh
demo=$(mktemp -d)
./fire build examples/tools/million.fire -o "$demo/sum"
(cd "$demo" && python3 -c 'open("rows.txt", "wb").write(b"north 11 21\nsouth 40 20\n" * 500000)' && ./sum)
# 20500000
```

The two sums use one-based columns and unsigned integer fields. `sumCsv` splits on literal commas without CSV quoting. The other calls count lines containing a literal, list matching regular file names, total logical bytes, and print JSON selections with raw strings. The scanner and JSON limits below apply. File order is unspecified.

The compiler checks literal arguments and links just the requested native routines. These are output operations for top-level `#eval` only. No file contents enter a proof. Checking and compiling do not open the named data files. The resulting program reads them at **run time** relative to its working directory. Run code you trust or isolate its input directory. Visible relative paths only, with `"."` allowed for directory walks. The runtime refuses links in input paths and skips links and hidden entries while walking. A missing file, invalid record or overflow exits with status 2.

Run `python3 -B bench/test_tool_evals.py` to exercise the compiler and a standalone program with changing input data.

### As checked functions

Seven of the operations are also ordinary checked functions that return a `u64` to your code, so you can combine, test and handle their results anywhere in a total definition. Run `./fire run examples/tools/library.fire`.

```fire
def ringRows() : u64 uses [Files.Read]
  throws [Files.Missing, Files.Denied, Files.Invalid, Files.Failure]
:= let path := bytes("examples/tools/sample.csv");
   let word := bytes("ring");
   try Files.countLines(borrow(path), borrow(word))
```

| Function | Returns | Errors |
| --- | --- | --- |
| `Files.countLines(path, literal)` | lines containing a byte literal | Missing, Denied, Invalid, Failure |
| `Files.sumColumn(path, column)` | sum of a whitespace-separated column | Missing, Denied, Invalid, Failure |
| `Files.sumCsv(path, column)` | sum of a comma-separated column | Missing, Denied, Invalid, Failure |
| `Files.fileBytes(dir)` | logical bytes of regular files below `dir` | Missing, Denied, Failure |
| `Files.countFiles(dir, substring)` | regular files whose name contains `substring` | Missing, Denied, Invalid, Failure |
| `Files.jsonCount(path, filter)` | JSON values matching `filter` | Missing, Denied, Invalid, Failure |
| `Files.jsonSum(path, filter)` | sum of `u64` JSON integers matching `filter` | Missing, Denied, Invalid, Failure |

- Every caller up to `#eval` declares `uses [Files.Read]`. `parFor` workers may combine `uses [Atomic, Files.Read]` when they catch all `Files.*` errors locally and the caller also declares `Files.Read`; library builds avoid `strerror` so concurrent callers and threads stay race-free. Paths, literals and substrings are borrowed `View`s of byte words, for example `borrow(bytes("rows.txt"))`. Column numbers are words, and the compiler must prove they are at least 1.
- Each call returns a value or one of the reserved errors, which the caller must `catch` or declare in `throws`. The program keeps running either way. Nothing is printed. `fileBytes` cannot report `Files.Invalid`, so declaring or catching it there is rejected.
- `Files.Missing`: a path component does not exist. `Files.Denied`: an empty, hidden (`.name`) or absolute component, a control byte or a word above 255 in the path, a symbolic link, the wrong kind of file, or a permission error, including one found deep in a walk. `Files.Invalid`: a literal containing LF or a word above 255, a substring containing NUL, or a malformed number, NUL byte or `u64` overflow in a summed column. `Files.Failure`: any other I/O error, or directories nested deeper than 64.
- These use the checked `examples/tools/core/*.fire` (`--lib`) scanners assembled by `bootstrap/tools-runtime.sh` with the slimmed `examples/tools/core/tools_os.c` (1,847 lines; matching/formatting/parallel-dispatch logic removed from C; retired `FIRE_TOOL_*` CLI drivers removed), separate from the standalone pure-Fire CLIs in `examples/tools/pure/`. Hidden entries are skipped and links are never followed. `"."` names the working directory for the two directory walks. Allocation failure still ends the process.
- `findFiles` and `selectJson` remain top-level `#eval` printers.
- Apple Silicon and Linux (`linux-x64`, `linux-arm64`): macOS x64 and Windows targets reject `Files.*` when compiling to native code. `bench/check_files.py` checks the rejected programs, answers on generated trees (including the parallel paths), every error, an error from a worker thread, and that repeated failures leak no descriptors.

## Trust and Axiom Transparency (`AGENTS.md` Rule 10)

Keep the four tool implementations and their trust boundaries distinct:

1. **Five standalone pure-Fire drop-in CLIs (`examples/tools/pure/{fdu,ffd,fgrep,fjq,fawk}.fire`)** — compiled directly via `./firec build --release` (`mode: checked`, `proof: verified`) on top of thin, **unproved** generic C11 shims: `runtime/os.c` (403 lines; `runtime/os.h` 134 lines), `runtime/float.c` (152 lines; `runtime/float.h` 24 lines), and `runtime/heap.c` (220 lines). Zero `tools_os.c`, zero `--lib`, zero `--system`. Verified with `./firec --axioms examples/tools/pure/<tool>.fire`:

   | CLI | Source bytes | Mode / Proof | Capabilities | `external_symbols` | `non_standard_symbols` |
   |---|---:|---|---|---|---:|
   | `fdu` | 32,415 | `checked` / `verified` | `Io, Dir, Cli` | 15 (13 `runtime/os.c`, 2 `runtime/heap.c`) | `none` |
   | `ffd` | 160,286 | `checked` / `verified` | `Io, Dir, Cli` | 25 (23 `runtime/os.c`, 2 `runtime/heap.c`) | `none` |
   | `fgrep` | 170,567 | `checked` / `verified` | `Io, Dir, Cli` | 23 (21 `runtime/os.c`, 2 `runtime/heap.c`) | `none` |
   | `fjq` | 257,613 | `checked` / `verified` | `Io, Cli` | 19 (15 `runtime/os.c`, 2 `runtime/float.c`, 2 `runtime/heap.c`) | `none` |
   | `fawk` | 261,372 | `checked` / `verified` | `Io, Cli` | 20 (14 `runtime/os.c`, 4 `runtime/float.c`, 2 `runtime/heap.c`) | `none` |

2. **`fnav` (`examples/tools/fnav.fire`)** — built by `examples/tools/build.sh` in trusted **`--system`** mode (skips proof checking except for `rank.fire` + `proof.fire` checked separately with `--check`; links `runtime/tools/linux_sys.c` on Linux). Never present `fnav` as formally proved Fire.
3. **`Files.*` / `#eval tools.*` library runtime (`bootstrap/tools-runtime.sh`)** — links Z3-proved checked `examples/tools/core/*.fire` `--lib` modules alongside the slimmed, **unproved** 1,847-line `examples/tools/core/tools_os.c` (syscall/thread/allocation wrapper only; matching, formatting, and grep/awk parallel dispatch live in checked Fire; retired `FIRE_TOOL_*` CLI drivers removed). Not linked into `hbench` or `examples/tools/pure/*`.
4. **Portable Go kits (`tools/portable/`)** — separate offline Go implementations (`cgo` disabled) used for Linux/Windows/macOS-x64 release archives. Never present portable Go archives as native Fire benchmark results.

## Conformance and held-out benchmark

Run the strict differential drop-in suites against the built native pure-Fire binaries:

```sh
./examples/tools/build.sh
for tool in fdu ffd fgrep fjq fawk; do
    python3 -B "bench/dropin/test_${tool}.py" ".fire-build/tools/$tool" || exit 1
done
```

Run the held-out, non-uniform, matched-concurrency 3-way benchmark runner (see [`bench/dropin/README.md`](../../bench/dropin/README.md) and the recorded Apple Silicon `--threads 1 --seed 20261231` Fire vs Blood vs Host Reference results in [`bench/dropin/results_macos_arm64.json`](../../bench/dropin/results_macos_arm64.json)):

```sh
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --threads 1
# Optional 3-way run with Blood drop-in binaries:
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --blood-dir /tmp/blood-bin --threads 1 --rounds 6 --warmups 2 --seed 20261231 --out bench/dropin/results_macos_arm64.json
```

Latest verification on frozen `d05db42` (`v0.0.3.7` + Wave 3): `bench/dropin/test_*.py` **192/192** passed (`fdu` 36, `ffd` 36, `fgrep` 51, `fjq` 42, `fawk` 27), `./firec code --demo-tools` passed, staged native `tools/portable/smoke.py` passed, and both `linux-arm64` and `linux-x64` cross-builds succeeded for all 5 CLIs. On untouched held-out `--seed 20261231` (`--threads 1`, `rounds=6`, `warmups=2`), pure Fire matches reference/oracle SHA-256 on **17/17** workloads, beats **16/16** timed host references (`1.08x`–`24.40x`), and beats Blood (`bawk 0.1.1`, `bdu 0.1.1`, `bfd 0.1.2`, `bgrep 0.1.7`, `bjq 0.1.1`) on **12/15** exact-parity 3-way workloads (virtual tie `1.00x` on `awk-access-filter-sum`; `0.97x` on `grep-long-literal-1t` and `fd-noignore-glob`). Known `bdu 0.1.1` differences (`du-posix-depth-c` defaulting to 1K vs POSIX 512B; `du-apparent-bytes` omitting directory `st_size`) are reported verbatim as `eq_blood: false` in `results_macos_arm64.json`.

The older `bench/tools.py` harness and [three-way comparison](../../bench/tools_blood.md) are **retired historical synthetic experiments** (see the notice at the top of `bench/tools_blood.md` for why they were not apples-to-apples).
