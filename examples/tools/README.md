# Five Fire utilities and a source navigator

## Download the five standalone tools

Choose a `fire-tools` archive from the [release assets](https://github.com/justrach/firelang/releases) or the [Fire downloads workflow](../../.github/workflows/downloads.yml). Each contains **`fgrep`, `ffd`, `fdu`, `fjq` and `fawk`**. Pick `x64` for Intel/AMD x86-64 or `arm64` for Apple Silicon and other 64-bit ARM machines.

| OS | Archive (replace `VERSION` and `CPU`) |
|---|---|
| Linux | `fire-tools-VERSION-linux-CPU.tar.gz` |
| macOS | `fire-tools-VERSION-macos-CPU.tar.gz` |
| Windows | `fire-tools-VERSION-windows-CPU.zip` |

**Check the version.** **v0.0.3.11** and the [source build](#build-or-test-the-archives) provide native Fire tools for all six targets. In v0.0.3.10, only the Apple Silicon macOS kit used Fire. The other five used Go, with different command syntax and behavior. Releases through v0.0.3.2 used Go for all six.

Compare the archive's SHA-256 with the entry in a trusted release `SHA256SUMS` before extracting it. Use `sha256sum FILE` on Linux, `shasum -a 256 FILE` on macOS or `Get-FileHash FILE -Algorithm SHA256` in PowerShell. Each archive unpacks to one directory named after the archive without its extension, containing five independent binaries (`.exe` on Windows), `VERSION`, `LICENSE` and a second `SHA256SUMS` for the contents. Run the tools in place or copy just the commands you need. No Fire installation is required. Use explicit paths if your system already has an `fgrep`.

For native Fire archives, replace `VERSION` with the version in the filename:

```sh
# Linux x64
tar -xzf fire-tools-VERSION-linux-x64.tar.gz
printf 'ring,17\nstride,25\n' | ./fire-tools-VERSION-linux-x64/fawk -F , '{s+=$2} END {print s}'  # 42
```

```powershell
# Windows x64 example
Expand-Archive .\fire-tools-VERSION-windows-x64.zip -DestinationPath .
'{"items":[{"name":"ring"}]}' | .\fire-tools-VERSION-windows-x64\fjq.exe -r '.items[].name'
```

The archives do not include `fnav` or the compiler's `tools.*` operations.

### Build or test the archives

Use a POSIX build host with a bootstrapped `./firec`, Zig 0.15.2 and Python 3.9+. Install the [compiler dependencies](../../README.md#build-from-a-checkout), then run from the Firelang repository root with a **new** output directory:

```sh
sh bootstrap/build.sh --seed
sh tools/package_tools.sh dist/utilities
(cd dist/utilities && shasum -a 256 -c SHA256SUMS)  # or sha256sum -c SHA256SUMS
```

The packager runs `./firec build --release --target` for each of the five `examples/tools/pure/*.fire` programs on `macos-x64`, `macos-arm64`, `linux-x64`, `linux-x64-v3`, `linux-arm64`, `windows-x64` and `windows-arm64`. It writes seven native archives, `VERSION` and `SHA256SUMS`. There is no Go fallback. Of the two for x64 Linux, take `linux-x64-v3` on a CPU with AVX2 and BMI2 (2013 and later): it scans faster, and [on an older CPU](../../docs/language.md#x86-64-v3) it stops with a message and status 127. `linux-x64` runs everywhere. Both are static.

On each target, extract the matching archive and run this command from the checkout, replacing `EXTRACTED_DIR` with the directory containing the binaries:

```sh
python3 -I tools/portable/smoke.py EXTRACTED_DIR
```

On Windows, use `py -3 -I tools/portable/smoke.py EXTRACTED_DIR`. Despite its historical path, the script checks the manifest and exercises only the five native Fire tools. For Unix conformance checks, see [the differential test suites](#conformance-and-held-out-benchmark).

For x64 Linux or Windows guest checks, [the Daytona runner](../../tools/daytona_tools.py) takes the archives in `dist/portable-tools`, verifies the checksums, and sends only the five executables and synthetic fixtures to private, network-blocked sandboxes. It checks for sandbox destruction and writes a sanitized report to `.fire-build/portable-tools/daytona.json`. This is optional and may incur compute charges. Use the hidden terminal prompt or `DAYTONA_API_KEY`, never a key in the command line. Omit `--os windows` to run both guests.

```sh
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' python -I -B tools/daytona_tools.py --os windows
```

### Historical Go measurements

`bench/scale_tools.py` and the measurements below concern the old Go kits, not the native Fire archives.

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

Both `examples/tools/build.sh` and `examples/tools/build_linux.sh` invoke `./firec build --release [--target linux-arm64|linux-x64] examples/tools/pure/<tool>.fire -o "$out/<tool>"` in parallel for `fgrep`, `ffd`, `fdu`, `fjq`, and `fawk` on top of the thin generic C11 shims in `runtime/os.c` (403 lines; `runtime/os.h` 134 lines), `runtime/float.c` (152 lines; `runtime/float.h` 24 lines), and `runtime/heap.c` (220 lines). Stripped `bootstrap/*.fire` size is **457,068 bytes** (`< 524,288` B; stage 2 and stage 3 compiler objects are byte-identical under `sh bootstrap/build.sh --seed`). `examples/tools/build.sh` also builds `fnav` separately in `--system` mode (using `harness/base.fire`, `runtime/tools/sys_*.fire`, `fault.fire`, `tree.fire`, and `nav/*.fire`, plus `runtime/tools/linux_sys.c` on Linux); On x64 Linux, `build.sh` also builds the five with `--target linux-x64-v3` into `$out/v3` (`FIRE_TOOLS_V3=0` leaves them out). `build_linux.sh` builds only the five pure-Fire CLIs (both `linux-arm64` and `linux-x64` cross-builds verified for all 5 CLIs).

- `fgrep` (`examples/tools/pure/fgrep.fire`): ERE regular expressions (`-E`/default) and `-F` fixed-string matching, `-i`, `-v`, `-w`, `-x`, `-c`, `-l`, `-n`, `-o`, `-q`, `-m`, `-A`/`-B`/`-C`, `-r`, `-e`, `--`, stdin `-`, and exit codes `0` (match), `1` (no match), `2` (error).
- `ffd` (`examples/tools/pure/ffd.fire`): the options of fd 10.5.2, with `-x`/`-X`, `-l`, `--format`, `--owner`, `--color` and `--hyperlink`, and the ignore files it reads. Not there: the classes `\p{...}`, `\pL` and `\PN` in a pattern, and commands (`-x`, `-X`, `-l`) on Windows.
- `fdu` (`examples/tools/pure/fdu.fire`): the options of GNU du without `--time` and `--time-style`: tab-separated `<size>\t<path>\n` output, directory totals, hard links counted once, and apparent bytes with `-b`.
- `fjq` (`examples/tools/pure/fjq.fire`): returns `null` on missing keys or out-of-range array indices (not exit 2), handles documents > 1 MiB, streams NDJSON, and supports `-r`, `-c`, `-e`, `-s`, `-n`, `-S`, `|`, `,`, `select`, `map`, `length`, `keys`, `type`, `has`, and `{}`/`[]` constructors.
- `fawk` (`examples/tools/pure/fawk.fire`): POSIX awk with the output of GNU awk: all of its statements, operators, variables and built-in functions, `-F`, `-v`, `-f`, output to files, pipes to and from commands (`print | cmd`, `cmd | getline`), `system`, `close` with the exit status, `fflush`, and `nextfile`, `delete` of a whole array, `length` of an array and `switch`, which many awks add. Of GNU awk it also has `IGNORECASE`, `RT`, `ERRNO`, `ARGIND`, `systime` and the patterns `BEGINFILE` and `ENDFILE`. `-S` or `--sandbox` refuses, as in GNU awk, all redirection, `system` and operands that the command line does not have; Fire Code runs `fawk` this way. Co-processes (`|&`) are not supported. In a UTF-8 locale, by the first of `LC_ALL`, `LC_CTYPE` and `LANG` that is set, `length`, `substr`, `index`, `match`, `split`, `printf`, `FS` and regular expressions work on characters, and classes, `tolower` and `toupper` know those of Unicode 15.1.0 from tables that `examples/tools/unicode_tables.py` makes; in other locales and with `-b` they work on bytes. The locale need not be installed. One regular expression with sets can tell about 125 groups of characters apart, and is refused beyond that. Options of GNU awk that would change nothing here are accepted (`-O`, `-s`, `-r`, `-t`, `-L`), and `-e` takes the text of a program; the others are refused with a message. So is what only GNU awk has: functions like `gensub`, `strftime` and `asort`, a third argument of `match` and a fourth of `split`, `@include`, arrays of arrays, and the variables `FPAT`, `FIELDWIDTHS`, `PROCINFO`, `SYMTAB` and `FUNCTAB`: a program that uses one of them ends with status 2 and its name, instead of doing something else than in GNU awk. In `fawk` for macOS, which does as the awk there, all these names are variables like any other, those that `fawk` knows elsewhere too.
- `fnav ACTION DIR QUERY` (native `build.sh` only, `--system`) builds a fresh in-memory index of `.fire` declarations and same-line calls, ignoring strings and `--` comments. `around` shows matching declarations and callers, one location per caller (32 results). `callpath` finds a shortest path between unambiguous names. `context` ranks up to eight matching declarations and their callers by identifier fragment. `status` accepts an empty query. This is lexical navigation, not type resolution. Duplicate names are left out of the graph, so choose a narrower directory when needed.

On macOS `fdu` does what the `du` there does with every command line that one takes, and what GNU `du` does with all others. `-B` is the option of GNU `du` there too, and without an option sizes are in 512-byte blocks or those of `BLOCKSIZE`.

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

1. **Five standalone pure-Fire drop-in CLIs (`examples/tools/pure/{fdu,ffd,fgrep,fjq,fawk}.fire`)** — compiled directly via `./firec build --release` (`mode: checked`, `proof: verified`) on top of thin, **unproved** generic C11 shims: `runtime/os.c` on macOS and Linux or `runtime/os_win.c` on Windows, plus `runtime/float.c` and `runtime/heap.c`. Zero `tools_os.c`, zero `--lib`, zero `--system`. The historical `runtime/os.c` symbol counts below were verified on `136a751` (with the `fold.fire`, `loop.fire`, `xloop.fire`, `xgenerate.fire`, and `generate.fire` fixes in this commit) with `./firec --axioms examples/tools/pure/<tool>.fire` (at `d05db42`, each imported 1 extra `runtime/heap.c` symbol: `15`/`25`/`23`/`19`/`20`):

   | CLI | Mode / Proof | Capabilities | `external_symbols` | `non_standard_symbols` |
   |---|---|---|---|---|
   | `fdu` | `checked` / `verified` | `Io, Cli, Dir, Atomic` | 28 (23 `runtime/os.c`, 5 `runtime/heap.c`) | `none` |
   | `ffd` | `checked` / `verified` | `Io, Cli, Dir, Atomic, Proc` | 33 (28 `runtime/os.c`, 5 `runtime/heap.c`) | `none` |
   | `fgrep` | `checked` / `verified` | `Io, Dir, Cli, Atomic` | 28 (23 `runtime/os.c`, 5 `runtime/heap.c`) | `none` |
   | `fjq` | `checked` / `verified` | `Io, Cli` | 22 (18 `runtime/os.c`, 4 `runtime/float.c`) | `none` |
   | `fawk` | `checked` / `verified` | `Io, Proc, Cli` | 24 (20 `runtime/os.c`, 4 `runtime/float.c`) | `none` |

2. **`fnav` (`examples/tools/fnav.fire`)** — built by `examples/tools/build.sh` in trusted **`--system`** mode (skips proof checking except for `rank.fire` + `proof.fire` checked separately with `--check`; links `runtime/tools/linux_sys.c` on Linux). Never present `fnav` as formally proved Fire.
3. **`Files.*` / `#eval tools.*` library runtime (`bootstrap/tools-runtime.sh`)** — links Z3-proved checked `examples/tools/core/*.fire` `--lib` modules alongside the slimmed, **unproved** 1,847-line `examples/tools/core/tools_os.c` (syscall/thread/allocation wrapper only; matching, formatting, and grep/awk parallel dispatch live in checked Fire; retired `FIRE_TOOL_*` CLI drivers removed). Not linked into `hbench` or `examples/tools/pure/*`.
4. **Historical portable Go kits** — separate Go implementations used for Linux, Windows and Intel macOS in v0.0.3.10. Never present portable Go archives as native Fire benchmark results.

## Conformance and held-out benchmark

Run the strict differential drop-in suites against the built native pure-Fire binaries:

```sh
./examples/tools/build.sh
for tool in fdu ffd fgrep fjq fawk; do
    python3 -B "bench/dropin/test_${tool}.py" ".fire-build/tools/$tool" || exit 1
done
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools
```

Run the held-out, non-uniform, matched-concurrency 3-way benchmark runner (see [`bench/dropin/README.md`](../../bench/dropin/README.md) and the recorded Apple Silicon `--threads 1 --seed 20261231` Fire vs Blood vs Host Reference results in [`bench/dropin/results_macos_arm64.json`](../../bench/dropin/results_macos_arm64.json)):

```sh
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --threads 1
# Optional 3-way run with Blood drop-in binaries:
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --blood-dir /tmp/blood-bin --threads 1 --rounds 6 --warmups 2 --seed 20261231 --out bench/dropin/results_macos_arm64.json
```

Historical verification on frozen `d05db42` (`v0.0.3.7` + Wave 3): `bench/dropin/test_*.py` **192/192** passed (`fdu` 36, `ffd` 36, `fgrep` 51, `fjq` 42, `fawk` 27), `./firec code --demo-tools` passed, staged native `tools/portable/smoke.py` passed, and both `linux-arm64` and `linux-x64` cross-builds succeeded for all 5 CLIs. On untouched held-out `--seed 20261231` (`--threads 1`, `rounds=6`, `warmups=2`), pure Fire matches reference/oracle SHA-256 on **17/17** workloads, beats **16/16** timed host references (`1.08x`–`24.40x`), and beats Blood (`bawk 0.1.1`, `bdu 0.1.1`, `bfd 0.1.2`, `bgrep 0.1.7`, `bjq 0.1.1`) on **12/15** exact-parity 3-way workloads (virtual tie `1.00x` on `awk-access-filter-sum`; `0.97x` on `grep-long-literal-1t` and `fd-noignore-glob`). Known `bdu 0.1.1` differences (`du-posix-depth-c` defaulting to 1K vs POSIX 512B; `du-apparent-bytes` omitting directory `st_size`) are reported verbatim as `eq_blood: false` in `results_macos_arm64.json`.

The older `bench/tools.py` harness and [three-way comparison](../../bench/tools_blood.md) are **retired historical synthetic experiments** (see the notice at the top of `bench/tools_blood.md` for why they were not apples-to-apples).
