# Six Fire utilities and a source navigator

## Download the standalone tools

Choose a `fire-tools` archive from the [release assets](https://github.com/justrach/firelang/releases) or the [Fire downloads workflow](../../.github/workflows/downloads.yml). Released archives through 0.0.3.15 contain **`fgrep`, `ffd`, `fdu`, `fjq` and `fawk`**. New builds also include [`fsed`](fsed.md). Pick `x64` for Intel/AMD x86-64 or `arm64` for Apple Silicon and other 64-bit ARM machines.

| OS | Archive (replace `VERSION` and `CPU`) |
|---|---|
| Linux | `fire-tools-VERSION-linux-CPU.tar.gz` |
| macOS | `fire-tools-VERSION-macos-CPU.tar.gz` |
| Windows | `fire-tools-VERSION-windows-CPU.zip` |

**Check the version.** **v0.0.3.11** and the [source build](#build-or-test-the-archives) provide native Fire tools for all six targets. In v0.0.3.10, only the Apple Silicon macOS kit used Fire. The other five used Go, with different command syntax and behavior. Releases through v0.0.3.2 used Go for all six.

Compare the archive's SHA-256 with the entry in a trusted release `SHA256SUMS` before extracting it. Use `sha256sum FILE` on Linux, `shasum -a 256 FILE` on macOS or `Get-FileHash FILE -Algorithm SHA256` in PowerShell. Each archive unpacks to one directory named after the archive without its extension, containing the independent binaries (`.exe` on Windows), `VERSION`, `LICENSE` and a second `SHA256SUMS` for the contents. Run the tools in place or copy just the commands you need. No Fire installation is required. Use explicit paths if your system already has an `fgrep`.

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

The packager runs `./firec build --release --target` for each of the six `examples/tools/pure/*.fire` programs on `macos-x64`, `macos-arm64`, `linux-x64`, `linux-x64-v3`, `linux-arm64`, `windows-x64` and `windows-arm64`. It writes seven native archives, `VERSION` and `SHA256SUMS`. There is no Go fallback. Of the two for x64 Linux, take `linux-x64-v3` on a CPU with AVX2 and BMI2 (2013 and later): it scans faster, and [on an older CPU](../../docs/language.md#x86-64-v3) it stops with a message and status 127. `linux-x64` runs everywhere. Both are static.

On each target, extract the matching archive and run this command from the checkout, replacing `EXTRACTED_DIR` with the directory containing the binaries:

```sh
python3 -I tools/portable/smoke.py EXTRACTED_DIR
```

On Windows, use `py -3 -I tools/portable/smoke.py EXTRACTED_DIR`. Despite its historical path, the script checks the manifest and exercises the six native Fire tools. For Unix conformance checks, see [the differential test suites](#conformance-and-held-out-benchmark).

For x64 Linux or Windows guest checks, [the Daytona runner](../../tools/daytona_tools.py) takes the archives in `dist/portable-tools`, verifies the checksums, and sends only the six executables and synthetic fixtures to private, network-blocked sandboxes. It checks for sandbox destruction and writes a sanitized report to `.fire-build/portable-tools/daytona.json`. This is optional and may incur compute charges. Use the hidden terminal prompt or `DAYTONA_API_KEY`, never a key in the command line. Omit `--os windows` to run both guests.

```sh
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' python -I -B tools/daytona_tools.py --os windows
```

### Historical Go measurements

`bench/scale_tools.py` and the measurements below concern the old Go kits, not the native Fire archives.

See the [head-to-head benchmark and reproduction commands](../../bench/tool_arena.md) for the standalone binaries, native Fire, Blood, standard CLI tools and indexed FSearch. The newer portable `fgrep -c` uses up to ten workers on a single large regular file, splits only after newlines and falls back to streaming if it cannot read stable, complete sections.

On a POSIX host, compare two or more **extracted** kits of the same architecture with `python3 -B bench/climb_tools.py OLD_DIR CANDIDATE_DIR --rounds 12`. The [runner](../../bench/climb_tools.py) alternates launch order, discards two warmups, checks output and requires a 3% reduction in median time to replace the incumbent per tool. Only the final choice is compared against the baseline on separate workloads. No system reference programs or downloads are required.

`fdu` uses up to four lanes for unrestricted top-level batches; workspace walks remain serial. On Unix, `ffd` uses the faster directory-entry path only with Go 1.26.3 or newer.

## Native Fire build and command reference

On Apple Silicon with the macOS Command Line Tools or on Linux (`x86_64` or `aarch64`), use the bootstrapped compiler to build the six utilities and the source navigator. Run these commands from the repository root.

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

To cross-build static musl Linux binaries of the six pure-Fire CLIs (`aarch64` or `x86_64`, requires `zig`):

```sh
FIRE_LINUX_ARCH=aarch64 ./examples/tools/build_linux.sh  # or FIRE_LINUX_ARCH=x86_64
```

Both build scripts compile the six checked Fire programs in `examples/tools/pure/` with `./firec build --release`. The generic C shims are `runtime/os.c`, `runtime/heap.c` and `runtime/float.c`. Native Windows builds use `runtime/os_win.c` in place of `runtime/os.c`. These C files are outside the proof boundary.

`examples/tools/build.sh` also builds `fnav` in `--system` mode. On x64 Linux it puts a second build of each of the six utilities in `$out/v3` for CPUs with AVX2 and BMI2. Set `FIRE_TOOLS_V3=0` to omit that build. `examples/tools/build_linux.sh` cross-builds all six utilities for Linux and omits `fnav`. The native script serializes proof checks in CI and accepts `FIRE_TOOLS_JOBS` to control local concurrency.

Run these commands from the repository root. The first command counts physical lines in each full C shim, including comments and code for other platforms. The stripped compiler sources must stay under 524,288 bytes. The seed build compares the stage 2 and stage 3 compiler objects.

```sh
wc -l runtime/os.c runtime/os_win.c runtime/os.h runtime/heap.c runtime/float.c
wc -c examples/tools/pure/*.fire
LC_ALL=C sed '/^[[:blank:]]*--/d' bootstrap/*.fire | wc -c
sh bootstrap/build.sh --seed
```

The POSIX and Windows shims share the argument, result and byte buffer implementation in [os.h](../../runtime/os.h). Only `os.c` and `os_win.c` enable it. Each still links independently. Thread storage, mapped memory and initial allocation use the platform's own routines. Reserving zero bytes on a mapped buffer keeps its view on both platforms.

The [runtime audit](../../bench/check_audit_policy.py) limits `os.c` to 400 physical lines. It also counts all three files together, including comments and declarations, with a ceiling of 1,104 lines. Each macOS and Linux target must fit within 400 nonblank preprocessed implementation lines **including the shared code**. Run the macOS check with Xcode and the Linux check with Zig for both glibc and musl. Both checks cover ARM64 and x64.

```sh
python3 -B bench/check_audit_policy.py --source-only --os-targets macos
python3 -B bench/check_audit_policy.py --source-only --os-targets linux
```

| Command | Try it | What it does |
| --- | --- | --- |
| [`fgrep`](pure/fgrep.fire) | `fgrep -nF 'error' build.log` | Search lines with basic regular expressions, `-E` for extended expressions, `-F` for literal text or `-P` for supported Perl patterns. |
| [`ffd`](pure/ffd.fire) | `ffd -e fire -t f . examples` | Find files with ignore rules, Unicode properties, custom output, `--owner` and color. On Unix, use `-x` or `-X` to run commands. |
| [`fdu`](pure/fdu.fire) | `fdu -sk examples` | Total disk usage, count hard links once, show apparent sizes with `-b` or modification times with `--time`. |
| [`fjq`](pure/fjq.fire) | `fjq -r '.name' package.json` | Filter JSON and NDJSON, load modules and process large documents with `--stream`. |
| [`fsed`](pure/fsed.fire) | `fsed -E 's/[0-9]+/#/g' data.csv` | Stream edits with GNU and Apple syntax. See [options, examples and limits](fsed.md). |
| [`fawk`](pure/fawk.fire) | `fawk -F, '{print $1}' data.csv` | Process delimited text with pattern-action rules, associative arrays and built-in functions. |

The [differential tests](../../bench/dropin/) show what is covered on each platform. Some host-specific behavior varies by utility version and locale.
- `fnav ACTION PATH QUERY` (native `build.sh` only, `--system`) indexes a directory or one visible, single-link `.fire` file, up to 256 KiB per source and 8 MiB total. Try `fnav around examples/ring.fire next`. The index contains declarations and same-line calls, ignoring strings and `--` comments. `around` shows matching declarations and callers, one location per caller (32 results). `callpath` finds a shortest path between unambiguous names. `context` ranks up to eight matching declarations and their callers by identifier fragment. `status` accepts an empty query. This is lexical navigation, not type resolution. Duplicate names are left out of the graph, so choose a narrower directory when needed.

Try `ffd -j 4 -e fire -e lean -t f .` to find both Fire and Lean sources. With several
extensions, `ffd` uses the last byte of each name to rule out impossible matches.
A possible match still goes through the full extension check, including Unicode case folding.

On Unix, `ffd` reads automatically discovered ignore rules only from regular
files or links to them. A named pipe called `.ignore` cannot stall a search or
lose data to it. To supply rules through a pipe, pass it explicitly, for example
`printf '%s\n' '*.tmp' | ffd --ignore-file /dev/stdin`.

Use `ffd -t d -t e .` for empty directories. Even a hidden file, an ignored path or a
dangling symlink makes a directory nonempty. The probe can stop at the first real entry.
For broad `ffd -t e` searches on APFS, a matching directory listing can already
give a positive child count. Fire skips the emptiness probe in that case and
still visits the children. Empty or unknown counts keep the normal probe.

These checks adapt the ideas behind Blood’s [extension filter](https://github.com/anomalyco/blood/blob/652909f082c77bcf3859f00bf0e8a61b37a5a82a/apps/bfd/walk.blood#L888-L940)
and [empty directory probe](https://github.com/anomalyco/blood/blob/652909f082c77bcf3859f00bf0e8a61b37a5a82a/apps/bfd/par_walk.blood#L487-L507) in checked Fire.
The macOS build uses the existing public directory APIs.

On macOS, `fdu` follows the system `du` for native options. It shows sizes in 512-byte blocks by default and respects `BLOCKSIZE`. Use `-B`, `--max-depth` or `--time` for GNU behavior. Negative depths are version dependent. For example, on macOS `-d -1` exits 64 and `--max-depth=-1` exits 1, as in GNU coreutils 9.12. The Linux build follows Ubuntu 24.04’s coreutils 9.4, where a negative depth means unlimited traversal.

For macOS apparent disk usage, run `fdu -Ask examples`. Like Apple’s `du -A`, it rounds each file and directory to a 512-byte block before adding them. GNU `--apparent-size` counts raw bytes. To skip matching names at any depth, use `fdu -sk -I node_modules -I '*.tmp' examples`. Each `-I` matches a single name, so matching directories and their contents are skipped. Use GNU `--exclude` for path patterns. Keep `-A` and `-I` with native options. US English bracket ranges follow macOS Latin-1 ordering. Other UTF-8 ranges use code-point order, which can differ from local sorting rules.

On macOS 15 and 26, the native `du` preserves UTF-8 filenames and applies `-t` only to directories. Starting with macOS 27, it converts names in the C locale and applies the threshold to files too. The directory's own line keeps the original operand. For a child of `tree/`, macOS 15.4 through 26.3 and macOS 27 print `tree/child`. Older releases and macOS 26.4 through 26.x print `tree//child`. In native mode, `fdu` reads the major and minor versions from `SystemVersion.plist` once before traversal. If unavailable, it uses the pre-15.4 behavior. File operations always use the original name.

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
- `Files.Missing`: a path component does not exist. `Files.Denied`: an empty, hidden (`.name`) or absolute component, a control byte or a word above 255 in the path, a symbolic link, the wrong kind of file, or a permission error, including one found deep in a walk. `Files.Invalid`: a literal containing LF or a word above 255, a substring containing NUL, or a malformed number, NUL byte or `u64` overflow in a summed column. `Files.Failure`: any other I/O error, or directories nested deeper than 64. If a walk meets several faults, it reports the one that a single thread would meet first, so the answer does not depend on timing.
- These use the checked `examples/tools/core/*.fire` (`--lib`) scanners assembled by `bootstrap/tools-runtime.sh` with the slimmed `examples/tools/core/tools_os.c`, separate from the standalone pure-Fire CLIs in `examples/tools/pure/`. Hidden entries are skipped and links are never followed. `"."` names the working directory for the two directory walks. Allocation failure still ends the process.
- `findFiles` and `selectJson` remain top-level `#eval` printers.
- Apple Silicon and Linux (`linux-x64`, `linux-arm64`): macOS x64 and Windows targets reject `Files.*` when compiling to native code. `bench/check_files.py` checks the rejected programs, answers on generated trees (including the parallel paths), every error, an error from a worker thread, and that repeated failures leak no descriptors.

## Trust and Axiom Transparency (`AGENTS.md` Rule 10)

Keep the four tool implementations and their trust boundaries distinct:

1. **Six standalone pure-Fire drop-in CLIs** use checked Fire and the unproved shims listed above. Each program has its own capabilities and imports. After building the native tools, print the compiler's trust manifest and inspect the symbols and shared libraries for the same build.

   ```sh
   for tool in fdu ffd fgrep fjq fawk fsed; do
       ./firec --axioms "examples/tools/pure/$tool.fire" || exit 1
       binary=".fire-build/tools/$tool"
       nm "$binary" || exit 1
       case $(uname -s) in
           Darwin) otool -L "$binary" || exit 1 ;;
           Linux) readelf -d "$binary" || exit 1 ;;
       esac
   done
   ```

   | CLI | Mode / Proof | Capabilities | `external_symbols` | `non_standard_symbols` |
   |---|---|---|---|---|
   | `fdu` | `checked` / `verified` | `Io, Cli, Dir, Atomic` | 28 (23 `runtime/os.c`, 5 `runtime/heap.c`) | `none` |
   | `ffd` | `checked` / `verified` | `Io, Cli, Dir, Clock, Atomic, Proc` | 39 (34 `runtime/os.c`, 5 `runtime/heap.c`) | `none` |
   | `fgrep` | `checked` / `verified` | `Io, Dir, Cli, Atomic` | 28 (23 `runtime/os.c`, 5 `runtime/heap.c`) | `none` |
   | `fjq` | `checked` / `verified` | `Io, Cli` | 23 (19 `runtime/os.c`, 4 `runtime/float.c`) | `none` |
   | `fawk` | `checked` / `verified` | `Io, Proc, Cli` | 26 (22 `runtime/os.c`, 4 `runtime/float.c`) | `none` |
   | `fsed` | `checked` / `verified` | `Io, Cli, Proc` | 20 (20 `runtime/os.c`) | `none` |

   The [CI audit](../../docs/ci.md) checks for unexpected runtime symbols and library dependencies. A verified function still relies on its imported C functions.

2. **`fnav` (`examples/tools/fnav.fire`)** — built by `examples/tools/build.sh` in trusted **`--system`** mode (skips proof checking except for `rank.fire` + `proof.fire` checked separately with `--check`; links `runtime/tools/linux_sys.c` on Linux). Never present `fnav` as formally proved Fire.
3. **`Files.*` / `#eval tools.*` library runtime (`bootstrap/tools-runtime.sh`)** — links Z3-proved checked `examples/tools/core/*.fire` `--lib` modules alongside the slimmed, **unproved** `examples/tools/core/tools_os.c` (syscall/thread/allocation wrapper only; matching, formatting, and grep/awk parallel dispatch live in checked Fire; retired `FIRE_TOOL_*` CLI drivers removed). Not linked into `hbench` or `examples/tools/pure/*`.
4. **Historical portable Go kits** — separate Go implementations used for Linux, Windows and Intel macOS in v0.0.3.10. Never present portable Go archives as native Fire benchmark results.

## Conformance and held-out benchmark

Run the strict differential drop-in suites against the built native pure-Fire binaries:

```sh
./examples/tools/build.sh
for tool in fdu ffd fgrep fjq fawk fsed; do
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
