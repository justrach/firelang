# Drop-In Conformance Suites & Normalized Benchmark

Strict differential conformance test suites and a held-out, non-uniform, matched-concurrency benchmark runner for the pure-Fire CLI drop-in replacements (`fdu`, `ffd`, `fgrep`, `fjq`, `fawk`, `fsed`).

## Fire 0.0.3.13 measurements

[See the macOS and Linux results](../../docs/measurements-0.0.3.13.md) for compiler `2f97e575`, including the four-worker search comparison, cases that ran slower, and cases that failed the byte comparison. The older tables below describe earlier commits and workloads.

## Stream editor

For [`fsed`](../../examples/tools/fsed.md), run the differential suite against the host sed or give it a GNU sed 4.9 executable named `gsed`. The additional single-worker measurements are opt-in. The default five Blood comparisons stay unchanged.

```sh
python3 -B bench/dropin/test_fsed.py .fire-build/tools/fsed
python3 -B bench/dropin/test_fsed.py .fire-build/tools/fsed --gnu --reference /path/to/gsed
python3 -B bench/dropin/bench_normalized.py --only sed --threads 1 --candidate-dir .fire-build/tools --corpus-root /path/to/corpora --split held --sed-reference /path/to/gsed --out sed.json
```

Omit `--sed-reference` for the host default. Each script gets a different public file. In GNU mode the harness invokes a temporary `gsed` symlink to the same candidate so the argument lists stay identical. The suite compares raw stdout, status, paths, file contents, modes and symlinks. It prints diagnostic samples on failure. It does not require diagnostic text to match.

To add Blood's `bsed`, which follows GNU sed, build it on its own and compare all three programs in GNU mode. Every program receives the same arguments, and the usual byte and exit checks apply. Keep these results separate from the default five comparisons.

```sh
python3 -B bench/dropin/build_blood_dev.py .fire-build/bsed --only bsed --macos-source
python3 -B bench/dropin/bench_normalized.py --only sed --threads 1 --candidate-dir .fire-build/tools --blood-dir .fire-build/bsed --corpus-root /path/to/corpora --split held --sed-reference /path/to/gsed --out bsed.json
```

## Conformance Suites

Each script takes a candidate binary path (or command name on `PATH`) on `argv[1]`. The suites compare **raw stdout and exit status** against the reference with the same flags. Individual suites also check error diagnostics or file effects. Recursive grep checks preserve the order of stdout even with four workers. The optional ripgrep candidate runs with `-j 1` to match the serial system grep.

| Script | Reference Tool | Key Covered Semantics |
|---|---|---|
| `test_fdu.py` | `/usr/bin/du` (and `gdu` or Python GNU `-b` oracle) | `-s`, `-k`, `-a`, `-c`, `-d N`, `-b` apparent bytes (regular files and symlinks only, as GNU coreutils >= 9.2), multi-path args, `<size>\t<path>\n`, hardlink inode dedup, symlinks not followed, missing path exit `> 0` |
| `test_ffd.py` | `fd` | `-H`/`--hidden`, `-I`/`--no-ignore`, `-t f\|d\|l`, `-e ext` (excluding `foo.jpg.bak`), `-F`, `-g`, `-i`/`-s`/smart-case, `-d N`, `-p`, `.gitignore` + negation, regex, exit codes |
| `test_fgrep.py` | `/usr/bin/grep` | `-F` (1B/3B/12B/32B needles + >64 KiB lines), regex (`-E`/default), `-i`, `-v`, `-w`, `-x`, `-c`, `-l`, `-n`, `-o`, `-q`, `-m N`, `-A/-B/-C`, `-b`, `-r`, `-e`, `--`, multi-file prefixing, stdin `-`, exit codes `0`/`1`/`2` |
| `test_fjq.py` | `/usr/bin/jq` | `-r`, `-c`, `-e`, `-s`, `-n`, `-S`, `null` on missing keys / out-of-range array indices (not exit 2), >2.5 MiB pretty mixed-key JSON, NDJSON streams, `\|`, `,`, `select`, `map`, `length`, `keys`, `type`, `has`, `{}`/`[]`, escapes & Unicode surrogates |
| `test_fsed.py` | Apple sed or GNU sed 4.9 | Scripts, address ranges, substitution, regexes, in-place edits, hold space, branches, binary streams, errors and GNU extensions |
| `test_fawk.py` | `/usr/bin/awk` | `-F` (char & regex), `-v var=val`, `-f progfile`, multi-file `NR`/`FNR`, `BEGIN`/`END`, pattern-action, `$0..$NF`, `NF`/`FS`/`OFS`, floats/negatives/string-to-0 coercion, associative arrays + `for (k in a)`, `if`/`else`/`while`/`for`, `print`/`printf`, `length`/`substr`/`split`/`sub`/`gsub` |

The GNU grep tests include fixed strings that contain NUL bytes under `-Fz`.
For patterns of equal byte length in the C locale, the first accepting
position determines the start of a match, even when it spans records.
The suite checks line numbers, byte offsets, the position left on seekable
stdin after `-m1`, and empty alternatives with `-o`. Some mixed-length
patterns and combinations with `-w` still differ from GNU grep.

### Self-Checking Against Host Reference Tools

```sh
python3 -B bench/dropin/test_fdu.py /usr/bin/du
python3 -B bench/dropin/test_ffd.py "$(command -v fd)"
python3 -B bench/dropin/test_fgrep.py /usr/bin/grep
python3 -B bench/dropin/test_fjq.py /usr/bin/jq
python3 -B bench/dropin/test_fawk.py /usr/bin/awk
python3 -B bench/dropin/test_fsed.py /usr/bin/sed
```

Notes:
- **Emulators**: `test_fawk.py` gives a program that runs in an emulator more time, and `test_fgrep.py` leaves out one limit of its memory. They see an emulated program by the processor that it is for. Set `FIRE_EMULATED=1` where that does not show it, as for x64 programs that `qemu-x86_64 -cpu qemu64` runs on an x64 host.
- **macOS `du -b`**: Stock `/usr/bin/du` lacks GNU `-b`. When `candidate` is `/usr/bin/du` itself and `gdu` is absent, `test_fdu.py` logs and skips `-b` cases while enforcing the strict Python GNU-`du -b` oracle (file and symlink `st_size`, nothing for directories, hard links once) for `fdu` and all other candidates.
- **Choosing the grep reference**. The suite uses the host `grep` for common flags and runs GNU-specific cases when GNU grep is available as the reference. It reports skipped cases, including flag conflicts when the candidate is `rg` (`-E`, `-r`, zero-count `-c` and multi-file input prefixes).
- **Inverted matches**. Fire follows GNU grep for `-v -o`. Without context, selected lines have no matching substring to print. Fire can still return success when it selects a line. Apple grep and ripgrep can print the whole selected line here. With context, `fgrep` can print matches on neighboring lines.

### Real-World & Differential Fuzz Suite (`test_realworld_fuzz.py`)

`test_realworld_fuzz.py` tests all five binaries against **non-hand-crafted** real files (every tracked `.json` file in this checkout incl. `package-lock.json` and `results_macos_arm64.json`, `/etc/passwd`, live `git log -n 300` across `\t`/`,`/`:`/`|`, repo markdown/source files, and repo directories) plus seeded randomized differential fuzzing (nested JSON/NDJSON with duplicate keys & UTF-8/escapes, arbitrary-`FS`/`RS` AWK tables incl. control bytes & >1,200 unique keys & all `len % 8` residues, UTF-8 & >64 KiB line grep corpora, and nested directory trees with `.gitignore` negations, symlinks, and cross-directory hardlinks):

```sh
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools --seed 20261219
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools --seed 99991
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools --quick
```

`fuzz_fjq.py` makes texts for the tokenizer of `fjq`, whole and broken, and compares output, messages and exit status with those of jq: `python3 -B bench/dropin/fuzz_fjq.py .fire-build/tools/fjq --cases 3000 --seed 1`.

Results on `.fire-build/tools` (0 failures across every run; `2,037` cases/seed in `~17s`, `739` quick in `~7s`):
- `fjq`: `298 real + 736 fuzz = 1034` cases/seed (exact match vs `/usr/bin/jq` on all tracked repo JSON and valid fuzz docs; numbers beyond RFC 8259 such as `01`, `1.`, `.5`, `NaN` and `Infinity` match as well, and after a runtime error both go on with the next input).
- `fawk`: `31 real + 481 fuzz = 512` cases/seed (exact match vs `/usr/bin/awk`).
- `fgrep`: `50 real + 100 fuzz = 150` cases/seed (exact match vs `/usr/bin/grep`).
- `ffd`: `64 real + 180 fuzz = 244` cases/seed (exact match vs `fd -j 1`).
- `fdu`: `56 real + 210 fuzz = 266` cases/seed (exact match vs `/usr/bin/du` and GNU `du -b` oracle; on cross-directory hardlink trees, non-summary modes assert exact `<size>\t<path>\n` format, directory set, non-hardlink file sizes, single-count hardlink inode dedup, and root `.`/`total` because `readdir` and `fts_read` order differ on which sibling link is credited first).

### Random Searches Against GNU grep (`fuzz_fgrep.py`)

`fuzz_fgrep.py` compares `fgrep` with `/usr/bin/grep` on random expressions and options in short lines, on what `-o` prints, on back-references with loops around them, on hits and line ends around the borders of 64-byte blocks and of reads, on words that stand in most lines among others that are almost the same, on expressions and lines with characters of one to four bytes, some of them broken, in the locale `C.UTF-8`, in which four in ten of the other all-ASCII cases run too, on directory trees, and on files of several megabytes that 1, 2, 4 or 8 threads divide among themselves. Standard output, the exit code and whether there is a message must agree. Case `i` of a seed is always the same. The differences from GNU grep 3.11 that are known are proved for each case by the rules in the file's docstring, never passed over by the look of a case. A case that fails is made smaller and printed as an entry for `FOUND` in `test_fgrep.py`, which the conformance suite then repeats.

```sh
python3 -B bench/dropin/fuzz_fgrep.py .fire-build/tools/fgrep                        # 1200 cases of seed 1, about a minute
python3 -B bench/dropin/fuzz_fgrep.py .fire-build/tools/fgrep --cases 20000 --seed 7
python3 -B bench/dropin/fuzz_fgrep.py .fire-build/tools/fgrep --kind large --seed 3
```

Where `grep` is not GNU grep, as on macOS, the reference is `ggrep`, which is its name from Homebrew. Characters outside ASCII and `-P` are left out where the reference has other tables than fgrep follows, and a line of the output says so.

One difference depends on more than the file: GNU grep keeps the larger buffer that a long line made necessary. A file whose first NUL byte is behind the first 96 KiB is searched as text up to there, unless a file with a long line came before it: `grep needle text-then-nul` prints lines of which `grep needle long-line text-then-nul` prints none. fgrep always prints them, with one thread or with many, and wherever the file stands.

### Random Trees for `ffd` and `fdu` (`fuzz_walk.py`)

`fuzz_walk.py` builds random trees (hidden and odd names, links, hard links, ignore files, closed directories) and compares `ffd` with `fd` and `fdu` with GNU `du` on random flags, with one and with several threads and sometimes with few open files allowed. With `-j 1` both sides must print the same bytes; the lines of `fd` with several threads are sorted, since it has no order then. A tree and its commands follow from the seed and the number of the tree. A failing case is made smaller and printed as shell commands.

```sh
python3 -B bench/dropin/fuzz_walk.py .fire-build/tools/ffd .fire-build/tools/fdu
python3 -B bench/dropin/fuzz_walk.py .fire-build/tools/ffd --trees 2000 --seed 7 --threads 1,4,8
```

### Random Programs for `fawk` (`fuzz_fawk.py`)

`fuzz_fawk.py` writes random awk programs with an input for each and compares `fawk` with an awk of the host: `gawk` decides, else `original-awk` (the BSD awk), else `/usr/bin/awk`; the first line of the output says which. Case `I` of seed `S` is always the same one. Where `gawk` decides only its answer counts: that another awk does as `fawk` is not enough, or `fawk` could become a mixture of all of them. The few kinds of programs for which it is enough are in `AGREED`, each with the reason (`sub()` without a match on an element or a field that does not exist, an element without a value that is printed or given to a function, a field that is given to a function that changes the record, `split()` at a match of nothing at the start, `RS` set between a paragraph and the first use of its fields). The smallest part that still differs has to be of that kind, another awk has to do as `fawk`, and the difference has to be gone when the program is changed so that the reason is. The run prints how often each came up. The docstring has the other two differences that are known, one of them that GNU awk 5.2.1 leaves an infinite field out of `$0` and ends the record with undefined bytes instead (`printf 'a 1e999 b\n' | gawk '{ $2 += 1; print }'`); more than 3 % of these fail the run too. A failing case is made smaller and printed as an entry for `cases` in `test_fawk.py`: when the fault is fixed, put it there.

On macOS its awk decides. It has faults of its own; the search looks for each with a small program first and leaves out what that awk gets wrong (`getline x` at the end of the input changes `x`, `0x10` is 16) and the programs about characters, and prints that with the reason. The candidate has to be the `fawk` for macOS.

```sh
python3 -B bench/dropin/fuzz_fawk.py .fire-build/tools/fawk                         # 4,000 cases, about a minute
python3 -B bench/dropin/fuzz_fawk.py .fire-build/tools/fawk --cases 50000 --seed 7
python3 -B bench/dropin/fuzz_fawk.py .fire-build/tools/fawk --kind keys --cases 500 # one kind of programs only
python3 -B bench/dropin/fuzz_fawk.py .fire-build/tools/fawk --seed 7 --case 4711    # one case again
```

`fawk` does as GNU awk on Linux and Windows and as the awk of the BSDs when it is built for macOS, whose awk that is: in `-Ft`, in the name of standard input, in the order in which commands end, in when the output is written if commands or files are opened or closed in between, and in the status when the output cannot be written. One thing is not followed: in a UTF-8 locale the awk of macOS (version 20200816) counts bytes in `length()` and `substr()`, although it matches and compares characters; `fawk` counts characters there, as POSIX wants and as the later versions of that awk do. `isBsd()` in `fawk.fire` says which, by the target and not by what the system has at run time, so a container without `/proc` changes nothing. `test_fawk.py` builds `fawk` for Linux with this one line changed too and compares it with `original-awk`; `--as-bsd` runs the whole suite on such a program.

What does not fit is told, not cut: a width, a precision or a text of 1 GiB or more ends the program with status 2. `test_fawk.py --large` checks that, which takes up to 12 GB of memory. `CONVFMT` and `OFMT` may ask for up to 4,000 digits.

For supported GNU extensions, diagnostic messages and differences on macOS, see [GNU awk features in fawk](../../docs/gnu-awk.md).

### Comparing two native Fire compilers

For [#182](../../docs/formal-compiler-proofs.md#code-generators-reviewed-in-182),
repeat the following on each native ARM64 or x86-64 host. Start in a seeded
checkout with the reference tools installed. Use a new output directory.

```sh
git worktree add --detach ../fire-915e978 915e978
(cd ../fire-915e978 && sh bootstrap/build.sh --seed)
python3 -B bench/dropin/check_compiler_pair.py --baseline-tree ../fire-915e978 \
    --out .fire-build/paired-tools
```

The script copies the historical Fire sources once and builds them with
each compiler's own launcher, linker and runtime. The layout of `Stat`
changed, so a shared runtime is unsafe. Both release binaries must pass
the current `test_*.py` suite for their tool. The untimed report records
source and compiler hashes, runtime inputs, `--axioms`, dev and release
symbols and libraries, and the test logs. A failure rejects the selection
and keeps both sets of binaries out of the output directory.

Use `--only fgrep` to check just one tool. To test a backport, supply the
same directory of checked programs to both with `--source-dir DIR`. Label
that comparison with the source hashes and report it separately. Only
after the selected suites pass, use each of `paired-tools/current` and
`paired-tools/baseline` as `--candidate-dir` with the same selections,
public split and worker count in the runner below. Require exact reference
parity on every workload and keep both reports with the build disclosures.
Results include runtime changes as well as compiler changes.

On Apple Silicon, we tested four experimental fixes to the sources from
`915e978` against both that compiler and the one in `c8ec1a52`. Both compilers built checked
programs with audited dependencies. The programs still differed from the macOS references on
filename encoding in `du`, ignore rules across multiple roots in `fd`,
`getline` and array iteration in `awk`, and malformed streams in `jq`.
The historical grep source passed 34,425 applicable checks with its own
compiler. With the current compiler it exceeded the 60-second deadline
on a backreference even in a separate uninterrupted run. These results
apply to historical source code. The timing gate rejected all five pairs.

The [native x86-64 follow-up](../../docs/evidence/blood-dev-889a66e2/paired-linux-x64.json)
used the [paired kernel harness](../hbench/README.md#compare-two-compiler-revisions)
for the first five hbench kernels. Both compilers used the baseline launcher
and shared the same linker and runtime. Each kernel had to match the C
output exactly. With one warmup and five timed
processes per program, the median matrix multiplication went from
121.75 ms to 39.19 ms, while sieve went from 147.45 ms to 190.55 ms.
The three other medians were higher by less than 7%. These are
whole-program comparisons on a hosted Linux VM without an idle gate.
They cannot isolate the cost of a specific optimization.

## Normalized Benchmark Runner

Use `--locale C` for the default run and repeat with an installed UTF-8 locale, such as `--locale en_US.UTF-8` on macOS. With a public split and `--threads 4`, add `--parallel-only` to run file search, disk usage and recursive grep. Single-file grep, awk and jq belong in the single-worker run. The JSON report records the requested locale and worker count.

For a stable comparison, check the five Blood releases before timing. The [manual Linux workflow](../../.github/workflows/dropin-held.yml) uses the same check. Choose `macos-arm64`, `linux-arm64` or `linux-x64` for the machine running the tools.

```sh
python3 -B bench/dropin/fetch_blood.py macos-arm64 .fire-build/blood --require-stable
```

Each stable download must resolve to its pinned release URL and match the archive SHA-256. If a release has changed, review the pins before running a new comparison. The command prints the executable hashes for comparison with `blood_binaries` in the benchmark JSON. Add `--verify` to check an existing directory against the downloads without replacing any files.

Use the same command without `--require-stable` to reproduce a pinned run after Blood releases a newer version. Stable CLI releases and development builds can differ. The historical tables below describe older binaries.

### Build Blood from source on Apple Silicon or Linux x64

Use a clean host with `jq` and either Xcode Command Line Tools on Apple Silicon or the [Linux release dependencies](../../.github/workflows/measure-awk-x64.yml) on x86-64. This runs upstream build scripts, so choose a machine without credentials. The output directory must be new.

```sh
python3 -B bench/dropin/build_blood_dev.py .fire-build/blood-dev
```

The script fetches `anomalyco/blood` at the tip of `dev` once. It verifies the seed compiler pinned by that commit, then runs Blood’s release build for each app. The five tools share one revision. Pass `--only bawk` to build just awk. The compiler stays in a temporary directory. Check `provenance.json` for the commit, seed, versions and SHA-256 hashes. To repeat a run, pass `--ref` followed by the recorded 40-character commit ID and choose another new directory.

By default the script builds one tool at a time. Pass `--jobs 2` to build two at once. Each tool gets a separate home, temporary directory and workspace. All builds use the same checkout and verified seed. The `build_jobs` field records the build concurrency. Benchmark worker counts are set separately.

For a local source comparison on Apple Silicon, select `--macos-source` explicitly.

```sh
python3 -B bench/dropin/build_blood_dev.py .fire-build/blood-dev --macos-source
```

This builds each entry point directly with Blood’s pinned compiler and macOS target flags, strips local symbols, signs the executable ad hoc and runs `codesign --verify --strict`. The record identifies `build_method` as `macos-source` and includes each app, entry point and executable hash. Only the compiler seed has an archive hash. Label these results as local source builds. This mode creates no release archives and runs no archive checks. A failed release build never switches modes automatically.

The hosted Mac adds `--shared-stage --jobs 2` for direct source builds. It checks out the release scripts, tools, standard library, packages and apps using Git sparse checkout. The seed compiler comes from the verified release archive, so the build can skip unrelated compiler sources, site and benchmarks. It loads the standard library, packages and all five apps once with `blood load --stage-only`. Each compiler process gets a private copy of the staged workspace and database. The `shared_stage` list in `provenance.json` records the app directories, including `bawk2` for `bawk`. A new checkout always starts with an empty database.

To check the build method on Apple Silicon, build twice at the same commit in fresh directories. Without `--shared-stage`, each tool gets its own single-app manifest. The following comparison checks the final signed executables.

```sh
python3 -B bench/dropin/build_blood_dev.py .fire-build/staged --macos-source --shared-stage --jobs 2
commit=$(jq -r .commit .fire-build/staged/provenance.json)
python3 -B bench/dropin/build_blood_dev.py .fire-build/isolated --ref "$commit" --macos-source --jobs 2
for tool in bfd bdu bgrep bjq bawk; do
    cmp ".fire-build/staged/$tool" ".fire-build/isolated/$tool" || exit 1
done
```

After the differential suites pass, check freshness immediately before comparing with the latest `dev` build.

```sh
python3 -B bench/dropin/build_blood_dev.py .fire-build/blood-dev --verify-dev
```

This reads the local build record, checks all five executable hashes and looks up the live branch tip. It prints the check time in UTC and the matching commit. It leaves the files untouched and never runs the binaries. Use `--only bawk` to check a single tool. A changed branch, missing tool, hash mismatch or failed lookup stops the check. If the branch moved, build in a fresh directory before timing.

Use `--blood-dir .fire-build/blood-dev` in the commands below. Save the check output and compare the executable hashes in the result JSON with those in `provenance.json`. A matching version number alone cannot identify a build. If the branch advances during timing, keep the results under the commit that ran.

Build each executable in place or use an independent copy. On macOS, giving one executable an extra hard link can change its system CPU time even when the bytes are identical. Check `candidate_nlink` and each entry's `nlink` in `blood_binaries` alongside the hashes. These counts describe the executables. Leave hard links in the input trees intact for the disk usage tests.

### Run the comparison

Run `bench/dropin/bench_normalized.py` on the public corpora for comparisons. Set `PATH` so `fd --version` reports the intended reference version (CI uses 10.5.2). The runner and the two `fd` conformance suites use this same executable.

```sh
python3 -B bench/dropin/check_bench_normalized.py
python3 -B bench/dropin/bench_corpora.py fetch --root DIR --splits dev,held
python3 -B bench/dropin/bench_normalized.py --corpus-root DIR --split dev --candidate-dir .fire-build/tools --blood-dir .fire-build/blood --threads 1 --out dev.json
# Freeze the binaries before using the held-out split.
python3 -B bench/dropin/bench_normalized.py --corpus-root DIR --split held --candidate-dir .fire-build/tools --blood-dir .fire-build/blood --threads 1 --out held.json
```

Each workload first runs the reference, Fire and Blood in separate processes. The runner checks stdout and exit status before taking any samples and checks them again on every warmup and timed run. Only parallel `fd` listings allow line sorting. Single-threaded traversals and awk arrays must agree byte for byte. A mismatch discards all timings for that workload. The remaining workloads still run, and the command exits nonzero after writing the JSON report. It records failed participants, exit codes, output sizes and digests, raw timings for passing workloads, and binary hashes. Run `--only fd --threads 4` separately to compare unordered parallel listings. Report the thread count and all mismatches alongside any comparison.

If a parallel recursive grep row fails on stdout alone, the runner follows up after the last workload. Each entry in `grep_output_checks` records an untimed repeat with the original arguments and another with only the worker count changed to one. Compare `repeat` with the original `status` for each program to see if its raw output changed. Equal serial hashes alone cannot establish that the parallel output differed only in order.

On rejected rows, `lf_vs_preflight_ref` compares the stdout in each `status`, `repeat` and `serial` result with the original parallel reference. `identical` means exact bytes. `order-only` means the bytes differ but every LF-terminated line appears the same number of times and any unterminated suffix is identical. `different` means the line content, counts or suffix differ. This check runs after all workloads and retains no raw stdout in the report. Even an order-only difference rejects the row and discards all timings.

### Recording CPU activity on macOS

Choose the minimum and median CPU idle thresholds before the session. For example, this command requires a 90% minimum and a 95% median in a 30-second window before launching the runner. It checks those thresholds again after the runner exits.

```sh
python3 -B bench/mac_idle.py --log activity.jsonl --min-idle 90 --median-idle 95 -- \
    python3 -B bench/dropin/bench_normalized.py --corpus-root DIR --split held \
    --candidate-dir .fire-build/tools --blood-dir .fire-build/blood \
    --threads 4 --parallel-only --out held-parallel.json
```

Use new paths for each session. Keep the entire JSONL log with the report, including failed windows. The default window uses six five-second `iostat` observations. `--attempts N` allows up to N preflight windows and the runner starts at most once. The wrapper returns 75 for a skipped launch or a failed postflight and preserves a nonzero child status. Overlapping observations include the workload itself. They provide context only and cannot establish isolation or justify removing individual timings.

The [manual Apple Silicon workflow](../../.github/workflows/measure-macos.yml) runs on `main`. It builds the checked tools, runs the differential suites, and compares against a pinned Blood source build by default. Select `blood_dev` to fetch the tip of Blood’s `dev` branch once for all five tools. The artifact’s `blood.json` records the resolved commit, compiler seed and binary hashes. Both worker counts share one newly downloaded public split. Compare the archived input hashes before comparing sessions. Changing registry indexes can give different results.

Select `primary_only` for a single comparison of the five tools on one hosted Mac. The workflow extracts the held-out inputs once, after the `ffd` tests and before the longer `fgrep`, `fjq` and `fawk` suites. This gives background activity from extraction time to settle before the workflow fetches Blood’s `dev` tip. After all five Fire tools pass their checks, it builds Blood with `--jobs 2`.

With `macos_source`, the hosted Mac prepares the corpus and Blood checkouts in a private Darwin temporary directory. It removes the checkout and private compiler databases after the idle checks and comparison, or before replacing a stale build. This keeps bulk file deletion out of the interval between compilation and the first idle observation.

Direct source sessions record six five-second CPU idle readings in `prebuild.json` after the Fire checks and before resolving Blood’s branch. Compare these readings with the preflight log to see whether the host was already busy before compilation. The diagnostic runs once and has no effect on eligibility.

After each rejected opening or closing window, `--diagnose-load` records a `busy` event on macOS. The `phase` field distinguishes `before` from `after`. The snapshot groups CPU usage by service category, with 100% representing one core. Unrecognized processes contribute to `other`, and a missing snapshot is recorded as `null`. Only the six `iostat` readings determine whether a window passes. A failed closing window always disqualifies the session.

The workflow checks all five Blood executable hashes and the live commit after each build and again immediately before timing. While waiting for a quiet Mac it repeats the same check between windows after every fourth failed 30-second window, as long as another window remains. This lets it discard an obsolete build early. A passing window still has to be followed by a successful launch check.

Only a verified change of the branch before timing can trigger a rebuild. The workflow allows four builds in all. Earlier attempts keep their receipts in `stale-1/` through `stale-3/`, with `before-idle.txt` for changes detected immediately after the build or `primary.idle.jsonl` for changes detected later. The last attempt keeps its records at the top level. A failed lookup, bad executable hash, build failure or exhausted idle window limit ends the job. Once timing starts, there is no retry. The two reports share one idle log and the same held-out inputs.

| Report | Tools | Workers per tool |
| --- | --- | ---: |
| `primary-4.json` | `ffd` and `bfd` | 4 |
| `primary-1.json` | `fdu`, `fgrep`, `fjq`, `fawk` and their Blood counterparts | 1 |

Both commands run once even if the first reports a mismatch. Any failed comparison fails the job. Review all file workloads and list exclusions when reporting per-tool results. Keep the fileless `awk-loop` control separate. A green run confirms the checks and CPU conditions. Use the recorded times to determine which tools won.

Select `complete_only` to check both worker tables on a single fresh Blood build. The workflow runs the four-worker parallel cases (`held-4.json`), the one-worker suite (`held-1.json`), the four-worker source lookups (`grep-definitions.json`) and the one-worker awk supplement (`everyday-awk.json`) in that order. All four reports share `complete.idle.jsonl`, `blood.json` and `manifest.json`. A failed idle window disqualifies the entire session. A parity failure discards timings for that workload and fails the job. The other reports still run once.

For the five-tool comparison, take all seven file searches from `held-4.json` and the four other tools from `held-1.json`. Keep the supplemental results separate. Use `macos_source` with either `primary_only` or `complete_only` to compile the upstream executables directly.

The full workflow also runs [six everyday awk programs](#optional-everyday-awk-workloads) and [source lookups](#optional-recursive-source-lookups) separately and independently checks all 20 kernels against C and a weather program against an exact integer reference. The weather run uses 3,746,704 NOAA observations from 2023 and 2024 and stops if the inputs change.

Each of the six sessions has its own idle log. After corpus extraction the workflow allows up to 40 consecutive 30-second windows for the Mac to settle. Later sessions allow ten windows. The minimum idle percentage must reach 90% and the median 95%. Once a session starts it runs just once. Its single postflight window must also pass. A busy host or a parity failure can turn the job red. Download the evidence artifact to distinguish failed controls from valid individual comparisons. A separate Linux job runs the [historical compiler comparison](../hbench/README.md#compare-two-compiler-revisions) on native x86-64.

If a primary comparison was skipped **before launch**, select either `single_worker_only` for `held-1` or `four_worker_only` for `held-4`. The workflow rebuilds both suites, checks all five Fire tools, fetches a fresh split and gives that session the full 40 preflight windows. It skips all other timings. Keep the new build identities, manifest and timings separate from the original run. Never repeat a launched session to replace a slow result, parity failure or busy postflight.

### Optional recursive source lookups

To check [four-worker recursive grep](https://github.com/justrach/firelang/issues/149) on nonempty results, search the full source tree for two function definitions. Each query runs once in filename mode and once in numbered-line mode. The development tree uses Go and the held tree uses LLVM and Clang. The queries are fixed in advance. Keep all four results, including misses and mismatches.

Select `grep_definitions_only` in the [Apple Silicon workflow](../../.github/workflows/measure-macos.yml) to run just this supplement. Like `primary_only`, it checks all five Fire tools, builds all five Blood tools from `dev`, verifies the tip and executable hashes before launch and requires quiet windows before and after timing. It never retries a launched session. Keep `grep-definitions.json`, `grep-definitions.idle.jsonl`, `blood.json` and `manifest.json` together.

```sh
python3 -B bench/dropin/bench_normalized.py --corpus-root DIR --split held \
    --candidate-dir .fire-build/tools --blood-dir .fire-build/blood \
    --grep-definitions --threads 4 --parallel-only --locale C \
    --warmups 2 --rounds 6 --out definitions.json
```

Fire uses grep syntax (`-r -I`). Both other commands use ripgrep syntax (`-uu`) to include hidden and ignored files. All three receive the same worker count, `-F`, literal, search root and output option (`-l` or `-n`). The runner rejects an empty result even if all three agree. It still checks raw output and exit status every time. Keep these selective lookups separate from the default searches that return matches across many files.

### Optional flat package selection

`--flat-jq` runs four single-worker comparisons in place of the default suite. A numeric threshold selects whole package records, then the same selection prints just one field. Each question runs once per encoding, on `packages.ndjson` and on the same records in the `packages.json` array. The array filter adds `.[] |`. All three programs receive identical arguments including `-c`.

Use `--split dev` for development. Keep `flat_jq_held.py` closed while tuning. Freeze the binaries before using `--split held`. Set `FIRE` and `BLOOD` to verified executable directories. Set `ORIGINAL` and `REPLICA` to two prepared corpus roots, each containing a `held` directory and its manifest.

```sh
set -e
python3 -B bench/dropin/test_fjq.py "$FIRE/fjq"
flat_packages() {
    python3 -B bench/dropin/bench_normalized.py --flat-jq --corpus-root "$1" --split held \
        --candidate-dir "$FIRE" --blood-dir "$BLOOD" --threads 1 --locale C \
        --warmups 2 --rounds 6 --out "$2"
}
flat_packages "$ORIGINAL" flat-original.json
flat_packages "$REPLICA" flat-replica.json
```

Report all four workloads separately for each root, including any failures. Check that the reference output hashes match within each encoding pair. Compare both package file hashes in the manifests across roots. Identical files give repeated measurements of one input. Keep these results separate from the default suite.

### Optional everyday awk workloads

`--everyday-awk` runs six new programs inspired by the behavior labels in [#156](https://github.com/justrach/firelang/issues/156).
The original 120 calls and inputs are unavailable. This supplement has its own report and does not count toward
the default score or establish how the original calls perform.

| Row suffix | Development question | Publication question |
| --- | --- | --- |
| `trim` | Trim both ends of every pretty-printed registry line using two substitutions. | Use one global substitution and print the changed lines. |
| `difference` | Print Contents rows whose last listed package is absent from the package table. | Print named package table rows whose metadata lacks a homepage. |
| `unique` | Print the first package for each version. | Keep the first row per description, including long descriptions. |
| `first` | Print each filename and its first line across three files. | Print just the first line of each of three files. |
| `regex` | Match terms in package descriptions. | Match prefixes and suffixes of package names. |
| `state` | Pair each package name with its installed size at or above a threshold. | Count consecutive rows in the same section and print long runs. |

The difference row compares package names across two files and emits whole records in input order.
Each process reads each named file once. A separate untimed `test_fawk.py` case subtracts whole lines using
`NR == FNR { seen[$0] = 1; next } !($0 in seen)`, including repeated, whitespace-sensitive and nearly identical records.
The two package formats derive from the same upstream index. The fetcher skips the first line of the index,
so the first record can have a placeholder name. No generated access logs are used.
[Development arguments](everyday_awk_dev.py) and [publication arguments](everyday_awk_held.py) give the
exact programs, flags and files. Leave the publication module closed while tuning.

Set `ROOT` to a public corpus directory and `FIRE` and `BLOOD` to verified executable directories.
Use `dev` during development. Freeze binaries and questions before the separate `held` run.

```sh
set -e
python3 -B bench/dropin/bench_corpora.py fetch --root "$ROOT" --splits dev,held
python3 -B bench/dropin/test_fawk.py "$FIRE/fawk"
run_everyday_awk() {
    python3 -B bench/dropin/bench_normalized.py --everyday-awk --corpus-root "$ROOT" --split "$1" \
        --candidate-dir "$FIRE" --blood-dir "$BLOOD" --threads 1 --locale C \
        --warmups 2 --rounds 6 --out "everyday-awk-$1.json"
}
run_everyday_awk dev
# Only after freezing binaries and questions on a quiet host
run_everyday_awk held
```

Keep the manifest and binary hashes with all six results, including failures. All participants receive
identical arguments. The usual byte and exit checks and 60-second per-process timeout apply.
The JSON field `supplement` is `everyday-awk`. Development times are for local use only.

#### Independent Linux x64 run

In the [December 26 run](https://github.com/justrach/firelang/actions/runs/51883311864), Fire
`034ce5d2` and Blood `2be76095` matched GNU awk 5.2.1 on all six public programs.
Fire passed 1,819 differential checks. The AMD EPYC runner had four virtual CPUs.
Before the run, CPU idle time had a minimum of 94.3% and a median of 98.6%.
After the run those figures were 99.5% and 99.8%.

| Program | Fire median (ms) | Blood median (ms) | Blood / Fire |
|---|---:|---:|---:|
| Trim spaces | 67.671 | 355.913 | 5.259× |
| Compare package names across files | 54.798 | 85.428 | 1.559× |
| Keep the first occurrence of each field | 10.654 | 13.249 | 1.244× |
| Print the first line of each file | 7.697 | 9.884 | 1.284× |
| Match a regular expression | 3.283 | 4.343 | 1.323× |
| Carry state across lines | 4.507 | 5.770 | 1.280× |

The geometric mean of the six ratios was **1.676×**. The [earlier changes to fawk](https://github.com/justrach/firelang/commit/6c0cdbc4e0f06b994ece1058ddcc9a8945d5f0b6)
avoid hashing some long keys in small arrays and repeating failed regex scans.
We measured the complete programs. The original 120 calls in [#156](https://github.com/justrach/firelang/issues/156)
were unavailable, so these numbers cover only the public programs described above.

[Samples, CPU activity and builds](../../docs/evidence/blood-dev-2be76095/everyday-linux-x64.json) ·
[Checked imports, symbols and libraries](../../docs/evidence/blood-dev-2be76095/everyday-linux-x64-symbols.txt)

Dispatch [Everyday awk on native Linux x64](../../.github/workflows/measure-awk-x64.yml) on `main`.
Each dispatch starts a fresh Ubuntu runner and builds Blood's [pinned dev revision](https://github.com/anomalyco/blood/commit/2be760954146114f702f28cea1e1ec0c43021d4c).
The upstream release checks use QEMU for other targets. The comparison runs the native `linux-x64` archive,
checked release `fawk` and GNU awk directly at one worker in the C locale, with two warmups and six measured rounds.

The idle observer samples aggregate `/proc/stat` CPU counters every five seconds. I/O wait and steal count as busy.
Each six-sample window must have at least 90% idle throughout and a median of at least 95%.
Up to 40 windows may precede the single launch. A failed postflight disqualifies the entire session.
Overlapping samples include the work itself and cannot certify isolation on a hosted VM.
Retain each artifact, including unsuccessful windows, proof and symbol disclosures, tool hashes and corpus manifest.
For independent repeats, dispatch again at the same Fire revision and compare the file hashes in both manifests.
Public indexes can change between runs.

### Generated smoke tests

Without `--corpus-root` and `--split`, the runner generates non-uniform fixtures for smoke tests with the seed given by `--seed`.

- **Access logs (`awk`)**: variable-width tab-delimited rows with variable URL lengths, query strings, non-numeric `"-"` sizes, and negative/float latencies.
- **Multi-MB JSON & NDJSON (`jq`)**: >2.5 MiB pretty-printed mixed-key-order JSON with optional nested objects/escapes/UTF-8 plus streaming NDJSON.
- **Mixed source corpus (`grep`/`rg`)**: `.fire`/`.rs`/`.py`/`.c`/`.md` files with varying line lengths, short + long literals, and ERE regexes.
- **Nested tree (`fd` & `du`)**: `.git` + nested `.gitignore` negations, hidden entries, symlinks (file/dir/broken), cross-directory hardlinks, and varied file sizes.

Concurrency defaults to `--threads 1`. Fire and Blood receive explicit matching `-j` arguments for grep, fd and du. The three generated single-file grep cases always use one thread. The host's `du` supplies only the reference output in parallel runs because it has no `-j` option. The runner passes `--no-config` to both `rg` and `bgrep`.

With several threads, name the size of the tree: an explicit `-j 4` costs `ffd` more time than `-j 1` between about 35 and 200 directories (x64 container under load, `ffd .`, median of 41 rounds, `-j 1` and `-j 4` in ms: 30 directories 1.01 and 1.12, 60: 1.19 and 2.06, 120: 1.49 and 1.90, 240: 2.28 and 2.20, 480: 2.77 and 2.60; `bfd` 0.1.5 for the same trees: 2.04 and 2.46, 2.23 and 2.57, 2.94 and 2.87, 4.19 and 3.22, 4.70 and 3.30); without `-j`, a tree of up to about 200 directories starts no threads.

```sh
# Reference baseline smoke check (no candidate binaries required)
python3 -B bench/dropin/bench_normalized.py --reference-only --quick

# Compare pure-Fire drop-in binaries at matched 1-thread parity
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --threads 1

# Optional 3-way comparison adding Blood drop-in binaries (--blood-dir DIR)
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --blood-dir /tmp/blood-bin --threads 1 --rounds 6 --warmups 2 --seed 20261231 --out smoke.json
```

Passing `--blood-dir DIR` adds `bdu -j N`, `bfd -j N`, `bgrep --no-config -j N` (without `-E`, since ERE is default in `bgrep`/`rg`), `bjq`, and `bawk` with rotated 3-way round ordering; omitting `--blood-dir` preserves the original 2-way Fire vs reference mode. In addition to `du-posix-summary-k`, `du-posix-depth-c`, and `du-apparent-bytes`, the suite includes `du-posix-depth-k-c` (`-k -d 2 -c`) for exact 3-way 1K-block parity across `fdu`, `bdu -j 1`, and `/usr/bin/du`.

`bench/dropin/bench_corpora.py` covers public corpora at real sizes, in two splits that share no file: tune on `--split dev`, publish from `--split held` (`AGENTS.md` Rule 6). The held-out queries are packed in `bench/dropin/held_out.py`, which nobody who tunes the tools may open; one that was seen must be replaced by someone who does no tuning.

Every tool runs with `LC_ALL=C` unless `--locale C.UTF-8` is given, and so do the suites and the random searches above, except for the cases of `test_fgrep.py`, `fuzz_fgrep.py`, `test_fawk.py` and `fuzz_fawk.py` about characters. `fawk` has the output of GNU awk in both. `ffd` and `fjq` work on characters in every locale. `fgrep` works on characters if the name of the locale says UTF-8 (`en_US.UTF-8`, `C.utf8`), whether that locale is installed or not, and on bytes otherwise, also with a locale for Latin-1; GNU grep falls back to `C` if a locale is not installed. Its tables are those of Unicode 15.1, as in glibc 2.39. Bytes that are no character match nothing, and a line that has some is not printed without `-a`; the message that the file is binary takes its place, as with GNU grep. A range like `[а-я]` goes by code point, where GNU grep, depending on the locale, sorts otherwise or reports an invalid collation character. What else is known to differ stands at the top of `test_fgrep.py`.

### Reproducing streaming JSON errors

For a one-byte `n` token, [jq 1.7.1](https://github.com/jqlang/jq/blob/jq-1.7.1/src/jv_parse.c#L510-L525) can read a second byte before checking the token length. On Ubuntu the same two files produced two different diagnostics. The Linux stream tests set `MALLOC_PERTURB_=165` and `GLIBC_TUNABLES=glibc.malloc.tcache_count=0` for **both** programs so glibc initializes recycled allocations too. The tests still compare the complete stdout, stderr and exit status. The timing harness uses its usual environment. Fire checks the token length first, as does [jq 1.8.1](https://github.com/jqlang/jq/blob/jq-1.8.1/src/jv_parse.c#L512-L527).

### Where `fjq` differs from jq 1.7.1

- The paths of modules and of `-L` that are printed have no `.` and `..` in them, but symbolic links in them stay.
- With `--stream` or `--stream-errors`, `input_line_number` where a file ends without a newline, and the line in `jq: error (at ...)`, can differ; so can `--stream-errors --slurp` over several files if one of them ends in the middle of a text.
- `toarray`, `trim`, `ltrim`, `rtrim`, `have_decnum`, `have_literal_numbers` and `@base32d` are there, as in later releases, and `pow10`, which jq has only if its C library has it.
- The last digit of `cbrt`, `tgamma`, `lgamma`, `log10`, `sinh`, `tanh`, `asinh` and their like can differ: jq prints what its C library makes of them (`27 | cbrt` is 3.0000000000000004 with glibc), `fjq` the nearest number. Near the zeros of the Bessel functions more digits differ, since glibc has fewer that are right there.
- `break` inside `try`, or behind a pattern with `?//`, is not caught by it, as in later releases.
- `TZ` is read by the rules of glibc, and `mktime` knows the years before 1900, on every system: jq leaves both to the C library, so that of macOS answers differently for `TZ=nonsense`, and refuses such years with `invalid gmtime representation`.
- `--help` and `--build-configuration` have texts of their own.
- A variable of the environment without `=`, which no shell makes, is left out.
- What `--seq` says about malformed texts, what `modulemeta` writes to standard error about a module with a mistake in it, and some of what stands after `jq: error:` on standard error, can differ in wording.

### Blood's own benchmark

`--split blood` asks what Blood's `blood-dev bench-cli-suite` asks of the five tools that Fire has a counterpart for: 12 workloads on the files of its corpus `cli-suite-corpus-v3`, generated here and checked against the SHA-256s that Blood's tests pin (`bench/dropin/blood_suite.py`).

```sh
python3 -B bench/dropin/bench_corpora.py fetch --root DIR --splits blood
python3 -B bench/dropin/bench_corpora.py run --root DIR --split blood --fire-dir DIR --blood-dir DIR
```

Two differences from Blood's runner: every tool gets the same `-j`, and `rg` and `bgrep` get `--include-zero` in `tree_count`, because `grep -c` names every file it reads. The files are synthetic and uniform, so by `AGENTS.md` Rule 6 they are neither for tuning nor for a headline. Name the split wherever a number from it appears.

## Historical 3-Way Results (Linux x86-64, `--threads 1`, `--seed 73914682`, December 2026)

These generated results predate the stricter output checks and explicit worker counts. Use a new public held-out run for current comparisons.

Fire at commit `3ad6fd6`, Blood's tools (bawk 0.2.0, bdu 0.1.3, bfd 0.1.5, bgrep 0.1.9, bjq 0.1.2), and the host's GNU Awk 5.2.1, jq 1.7, ripgrep 14.1.0, fd 10.5.2 and GNU du 9.4, on an Intel Xeon at 2.3 GHz with nothing else running. 6 rounds after 2 warmups in rotated order, one run with a seed that no earlier run had used. Median milliseconds; above 1× Fire is faster. Raw samples and checksums: [`results_linux_x86_64.json`](results_linux_x86_64.json).

| Workload | Fire | Blood | Reference | Reference / Fire | Blood / Fire |
|---|---:|---:|---:|---:|---:|
| `awk-access-filter-sum` | 8.78 | 11.02 | 32.86 | 3.74× | 1.26× |
| `awk-access-status-hist` | 7.77 | 10.74 | 26.97 | 3.47× | 1.38× |
| `awk-access-coerce-regex` | 10.71 | 14.84 | 29.85 | 2.79× | 1.38× |
| `jq-pretty-filter` | 9.66 | 8.65 | 77.50 | 8.02× | 0.90× |
| `jq-ndjson-construct` | 10.32 | 20.72 | 57.25 | 5.55× | 2.01× |
| `jq-pretty-sort-keys` | 15.58 | 48.06 | 68.94 | 4.43× | 3.09× |
| `grep-short-literal-1t` | 1.53 | 1.95 | 3.25 | 2.13× | 1.27× |
| `grep-long-literal-1t` | 2.22 | 2.06 | 2.91 | 1.31× | 0.93× |
| `grep-regex-1t` | 2.66 | 2.50 | 4.14 | 1.56× | 0.94× |
| `grep-multifile-matched` | 1.91 | 2.68 | 3.94 | 2.06× | 1.40× |
| `fd-ext-fire` | 1.39 | 1.64 | 3.96 | 2.86× | 1.18× |
| `fd-regex-hidden-path` | 1.96 | 2.09 | 4.56 | 2.33× | 1.07× |
| `fd-noignore-glob` | 1.43 | 1.60 | 3.09 | 2.17× | 1.12× |
| `du-posix-summary-k` | 1.93 | 2.07 | 2.82 | 1.46× | 1.07× |
| `du-posix-depth-c` | 1.62 | 1.73 | 2.90 | 1.79× | 1.07× |
| `du-posix-depth-k-c` | 1.53 | 1.89 | 3.43 | 2.24× | 1.24× |
| `du-apparent-bytes` | 2.16 | 2.21 | 2.94 | 1.36× | 1.02× |

All 17 Fire outputs are the same bytes as the reference's. So are Blood's.

- Against the reference tools Fire is more than 5% faster in 17 of 17 workloads and slower in none.
- Against Blood it is more than 5% faster in 13 and more than 5% slower in 3: `jq-pretty-filter`, `grep-long-literal-1t`, `grep-regex-1t`.
- Most of these runs take one to three milliseconds, and starting a process is a good part of that.

## Held-Out 3-Way Results (Apple Silicon, `--threads 1`, `--seed 20261231`)

> **Historical.** These rows compare the 2026-12-19 tools with Blood releases that have been replaced since (`bgrep 0.1.9`, `bfd 0.1.5`, `bdu 0.1.3`, `bjq 0.1.2` and `bawk 0.1.3` are newer and faster), on generated files so small that much of each time is process start. Do not quote them for the current tools. Use `bench_normalized.py --corpus-root DIR --split held` for current comparisons.

Generated **once** from `.fire-build/tools` (built from frozen `d05db42`, `v0.0.3.7` + Wave 3, after `sh bootstrap/build.sh --seed` produced byte-identical stage 2/3 compiler objects) with **zero tuning or re-runs on `--seed 20261231`** (`AGENTS.md` Rule 6). Raw samples, unrounded medians/mins/maxes, Blood binary metadata, and SHA-256 digests live verbatim in [`results_macos_arm64.json`](results_macos_arm64.json).

### Run Metadata

- **UTC**: `2026-12-19T03:15:54.097039+00:00`
- **OS / Machine**: `Darwin 27.0` / `arm64`
- **Concurrency / Seed / Mode**: `threads: 1`, `seed: 20261231`, `quick: false`
- **Sampling**: `rounds: 6`, `warmups: 2` (rotated 3-way launch order)
- **Corpus sizes**: `access_tsv_bytes: 11670905`, `events_pretty_bytes: 3865059`, `events_ndjson_bytes: 1169280`, `corpus_all_bytes: 2413033`, `corpus_file_count: 400`, `repo_a_files: 1000`
- **Blood binaries** (`/private/tmp/blood-bin`):
  - `bawk`: `bawk 0.1.1` (`1,357,504` B, sha256 `43a0b95f606d…`)
  - `bdu`: `bdu 0.1.1` (`1,426,272` B, sha256 `5b5e4ceb1474…`)
  - `bfd`: `bfd 0.1.2` (`1,506,800` B, sha256 `cb1d65852b37…`)
  - `bgrep`: `bgrep 0.1.7` (`2,728,080` B, sha256 `f93298fdfb28…`)
  - `bjq`: `bjq 0.1.1` (`2,065,776` B, sha256 `357ce3b1be61…`)
- **Reference binaries**:
  - `du`: `/usr/bin/du`
  - `fd`: `/Users/rachpradhan/.local/bin/fd`
  - `rg`: `/opt/homebrew/Cellar/ripgrep/15.1.0/bin/rg`
  - `grep`: `/usr/bin/grep`
  - `jq`: `/usr/bin/jq`
  - `awk`: `/usr/bin/awk`

### 17-Workload 3-Way Results

Cells show `median (min)` in milliseconds (rounded with Python `:.3f`; ratios `:.2f`). `blood/fire > 1.00x` and `ref/fire > 1.00x` mean pure Fire is faster; `< 1.00x` means slower.

| Workload | Fire (ms) | Blood (ms) | Reference (ms) | `blood/fire` | `ref/fire` | Parity |
|---|---:|---:|---:|---:|---:|---|
| `awk-access-filter-sum` | 9.401 (8.938) | 9.387 (8.896) | 205.619 (204.342) | 1.00x | 21.87x | ref=pass, blood=pass |
| `awk-access-status-hist` | 8.670 (8.244) | 8.796 (8.394) | 211.519 (210.056) | 1.01x | 24.40x | ref=pass, blood=pass |
| `awk-access-coerce-regex` | 13.729 (13.509) | 18.863 (18.489) | 236.136 (230.913) | 1.37x | 17.20x | ref=pass, blood=pass |
| `jq-pretty-filter` | 12.436 (12.070) | 13.080 (12.268) | 87.162 (85.707) | 1.05x | 7.01x | ref=pass, blood=pass |
| `jq-ndjson-construct` | 12.582 (11.436) | 19.934 (18.299) | 57.089 (54.811) | 1.58x | 4.54x | ref=pass, blood=pass |
| `jq-pretty-sort-keys` | 15.511 (15.080) | 19.172 (18.859) | 81.901 (79.306) | 1.24x | 5.28x | ref=pass, blood=pass |
| `grep-short-literal-1t` | 4.234 (3.629) | 5.096 (4.686) | 5.974 (5.064) | 1.20x | 1.41x | ref=pass, blood=pass |
| `grep-long-literal-1t` | 4.237 (4.078) | 4.095 (3.955) | 4.975 (4.795) | 0.97x | 1.17x | ref=pass, blood=pass |
| `grep-regex-1t` | 4.674 (4.612) | 5.211 (5.047) | 5.460 (5.260) | 1.11x | 1.17x | ref=pass, blood=pass |
| `grep-multifile-matched` | 10.178 (9.597) | 11.176 (10.807) | 15.090 (14.634) | 1.10x | 1.48x | ref=pass, blood=pass |
| `fd-ext-fire` | 4.733 (4.462) | 4.891 (4.596) | 8.745 (8.058) | 1.03x | 1.85x | ref=pass, blood=pass |
| `fd-regex-hidden-path` | 4.874 (4.654) | 5.502 (4.704) | 22.358 (21.000) | 1.13x | 4.59x | ref=pass, blood=pass |
| `fd-noignore-glob` | 4.887 (4.389) | 4.743 (4.540) | 8.315 (7.935) | 0.97x | 1.70x | ref=pass, blood=pass |
| `du-posix-summary-k` | 5.008 (4.830) | 5.509 (5.111) | 5.880 (5.304) | 1.10x | 1.17x | ref=pass, blood=pass |
| `du-posix-depth-c` | 5.277 (4.687) | 5.800 (5.080) | 5.833 (5.372) | 1.10x | 1.11x | ref=pass, blood=diff* |
| `du-posix-depth-k-c` | 4.629 (4.595) | 5.055 (4.759) | 4.980 (4.568) | 1.09x | 1.08x | ref=pass, blood=pass |
| `du-apparent-bytes` | 4.740 (4.625) | 5.106 (4.884) | — (—) | 1.08x | — | ref=oracle, blood=diff* |

`*` Known `bdu 0.1.1` semantic differences recorded verbatim (`eq_blood: false`, zero stdout rewriting):
- `du-posix-depth-c`: `bdu -j 1 -d 2 -c` defaults to 1K blocks (`blood_stdout_sha256: 0583564ccfb5…`, matching `du-posix-depth-k-c`'s `expected_sha256`) instead of POSIX 512-byte blocks (`dfc9b759fb15…`).
- `du-apparent-bytes`: **correction.** This row was recorded as a `bdu` difference, but the error was ours. GNU `du -b` has counted only regular files and symlinks since coreutils 9.2 (2023-03-20). `bdu` (`062189df7f54…`) follows that; the Python oracle and `fdu` (`b555d41bc6ca…`) added directory `st_size`, the pre-9.2 behaviour. No GNU `du` was present on this host to catch it. The oracle is fixed, and `test_realworld_fuzz.py` now checks it against the host `du` where that is GNU >= 9.2.

### Candid Assessment

- **Parity**: Pure Fire matches the host reference SHA-256 on all **16/16** timed host-reference workloads (`eq_ref: true`); on `du-apparent-bytes` it matched only an outdated oracle and did not match current GNU `du -b` (see the correction above). No output was rewritten (only unordered `for(k in c)`, `fd`, and `du -d` directory traversal lines are sorted). Blood matches on all **15/15** exact 3-way workloads (`du-posix-depth-k-c` gives exact 3-way 1K-block parity for `du -d 2 -c`).
- **Vs Host Reference (`--threads 1`)**: Pure Fire beats **16/16** timed host references (`1.08x`–`24.40x`): `fawk` `17.20x`–`24.40x` vs `/usr/bin/awk`, `fjq` `4.54x`–`7.01x` vs `/usr/bin/jq`, `ffd` `1.70x`–`4.59x` vs `fd -j 1`, `fgrep` `1.17x`–`1.48x` vs `rg -j 1`, and `fdu` `1.08x`–`1.17x` vs `/usr/bin/du`.
- **Vs Blood (`--threads 1`)**: On the 15 exact-parity 3-way workloads, pure Fire beats Blood on **12/15** (`1.01x`–`1.58x`, led by `jq-ndjson-construct` `1.58x`, `awk-access-coerce-regex` `1.37x`, `jq-pretty-sort-keys` `1.24x`, and `grep-short-literal-1t` `1.20x`), virtually ties on `awk-access-filter-sum` (`9.401` vs `9.387 ms`, unrounded `0.9986x`, displayed `1.00x`), and slightly trails (`0.97x`) on `grep-long-literal-1t` (`4.237` vs `4.095 ms`, `+0.142 ms`) and `fd-noignore-glob` (`4.887` vs `4.743 ms`, `+0.144 ms`). Pure Fire is also faster on `du-posix-depth-c` (`1.10x`), where the default block sizes differ. The `1.08x` on `du-apparent-bytes` does not count, because `fdu` gave the wrong total there.
- **Verification Gate (`d05db42`)**: Stripped `bootstrap/*.fire` `457,068` B (`< 524,288` B); `sh bootstrap/build.sh --seed` byte-identical stage 2 == stage 3; `runtime/os.c` `403` lines (`os.h` `134`, `float.c` `152`, `float.h` `24`, `heap.c` `220`); `./examples/tools/build.sh` plus `linux-arm64` and `linux-x64` cross-builds (`examples/tools/build_linux.sh`) succeeded for all 5 CLIs; conformance suites `192/192` passed (`fdu` 36, `ffd` 36, `fgrep` 51, `fjq` 42, `fawk` 27); `./firec code --demo-tools` and staged native `tools/portable/smoke.py` passed.
