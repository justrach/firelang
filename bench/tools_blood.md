# Compare the five Fire utilities with Blood

> **Notice — Retired Historical Synthetic Experiment**
>
> The December 2026 comparison recorded below is a **retired historical synthetic experiment** and is **not** a valid apples-to-apples benchmark. Specifically:
> - **Subset CLIs vs. full drop-ins:** The benchmarked Fire tools implemented narrow command subsets with harness output normalizations (replacing `\t` with space for `fdu`, comparing regular-file byte totals against `find + stat + awk` instead of `du`, literal-only `fgrep`, no `.gitignore`/regex in `ffd`, <1 MiB single-value `fjq`, unsigned integer `sum($N)`/`{print $N}` in `fawk`), rather than drop-in parity with `bgrep`, `bfd`, `bdu`, `bjq`, `bawk`, or upstream tools.
> - **Benchmark-tuned fast paths & synthetic uniform fixtures:** Both the tools and compiler (`bootstrap/neon_bytes.fire`) included fast paths specialized for the uniform test inputs (`sensor,21\nsensor,20\n`, compact single-key JSON, flat generated trees).
> - **Unmatched concurrency:** `fawk` and single-file `fgrep` dispatched up to 12 worker threads on single-file sequential inputs against single-threaded reference and Blood runs.
> - **C driver architecture:** The executables ran `main()`, CLI parsing, I/O, threading, and private Darwin directory calls inside a ~3,000-line C driver (`examples/tools/core/tools_os.c`) calling Fire `--lib` kernels rather than standalone pure-Fire programs.
> - **Go release kits:** Non-Apple-Silicon release kits (and 0.0.3.2 across all targets) shipped portable Go implementations (`tools/portable/`) rather than native Fire binaries.
>
> See [`AGENTS.md`](../AGENTS.md) for Fire's mandatory benchmarking rules and Path 2 commitment to true standalone pure-Fire drop-in CLIs on held-out non-uniform corpora with matched concurrency.

On Apple Silicon, start from the same setup as [the Fire utility suite](../examples/tools/README.md#reproduce-the-comparison). Use the local bootstrapped compiler, Python 3.9 or newer, macOS command line tools, ripgrep, fd, jq and the system versions of find, stat and awk.

```sh
# Hard-blocked without --allow-retired-synthetic (AGENTS.md rules 4, 12).
# Do not cite these numbers. Use bench/dropin/ instead.
python3 -B bench/tools_blood.py --allow-retired-synthetic     # 14 workloads, 30 rounds
python3 -B bench/scale_blood.py --allow-retired-synthetic     # 7 larger ones, 6 rounds
python3 -B bench/tool_scorecard.py dist/bench/Fire-vs-Blood.json dist/bench/Fire-vs-Blood.html
```

The second script uses the inputs from [scale_tools.py](scale_tools.py): a 100 MB text file, the same file piped ten times, a tree of 100,000 files and a JSON document just under 1 MiB. It needs about 200 MB of free disk space.

The runner builds a private copy of the Fire tools. It downloads five pinned macOS arm64 releases from [Blood](https://blood-lang.org/), checks their archive hashes and verifies their code signatures. It runs the comparisons in a temporary directory under a common read-only sandbox with networking disabled. The tools are removed after the run. Use `--archives DIR` for offline reruns with the original tarballs, named like `bgrep-0.1.7-macos-arm64.tar.gz`.

## Read the results

The headline counts lower median times between Fire and Blood on the five fixtures from [tools.py](tools.py). The third column of timings is the original reference command. Each result applies to that task on that machine. These tools have different feature sets.

- Each program runs three warmups, then 30 timed samples. The six possible orders each run five times. Use `--rounds 6` for a quick check or `--core-only` to skip the nine extra cases.
- The timer includes process startup, execution and collecting stdout through a pipe. It excludes compilation, fixture generation and checking answers. The worker checks every exit code and output against an independently generated expected result.
- File lists and multi-file searches are compared after sorting complete lines. For sizes, a single tab separator is treated as a space. Both tools sum apparent bytes for regular files without links. The reference runs find, stat and awk together.
- The extra workloads use generated local inputs. All searchers get the same 2,530 explicit file paths, with one matching line per file. There is no repository discovery. All JPG matches have the exact lowercase suffix. JSON uses one array and sums use positive integer fields.
- Blood's published scores use other inputs and machines. No times from the website enter this comparison. The JSON records raw milliseconds, versions, hashes, commands, run order and expected output hashes.

## Local comparison on 17 December 2026

Fire had the lower median on all 21 workloads. Apple M4 Pro, macOS 27.2.1. Medians are in milliseconds.

- **Fire:** built from source with the compiler at `b6155ea`. The macOS tools download for 0.0.3.2 contains the portable Go versions instead, so build from source to reproduce these numbers.
- **Blood:** the macOS arm64 releases of bgrep 0.1.7, bfd 0.1.2, bdu 0.1.1, bjq 0.1.1 and bawk 0.1.1. `tools_blood.py` pins their SHA-256 hashes.

| Task | Fire | Blood | Blood time / Fire time |
|---|---:|---:|---:|
| Count matching lines in 100 MB | `fgrep` 4.568 | `bgrep` 14.570 | 3.19× |
| Find 100,000 files | `ffd` 37.018 | `bfd` 108.878 | 2.94× |
| Sum logical sizes of 100,000 files | `fdu` 35.519 | `bdu` 100.176 | 2.82× |
| Extract 49,931 names from 1 MiB of JSON | `fjq` 3.591 | `bjq` 7.665 | 2.13× |
| Sum a column from a 1 GB pipe | `fawk` 417.233 | `bawk` 1338.573 | 3.21× |
| Count matching lines in a 1 GB pipe | `fgrep` 192.591 | `bgrep` 442.664 | 2.30× |
| Sum a column of 100 MB | `fawk` 44.628 | `bawk` 138.005 | 3.09× |
| Count matching lines in 262,144 lines | `fgrep` 2.712 | `bgrep` 4.031 | 1.49× |
| List 1,200 matching files | `ffd` 3.197 | `bfd` 3.840 | 1.20× |
| Sum logical sizes of 1,200 files | `fdu` 2.779 | `bdu` 3.694 | 1.33× |
| Extract 12,000 JSON strings | `fjq` 2.483 | `bjq` 3.729 | 1.50× |
| Sum a column of 200,000 rows | `fawk` 3.276 | `bawk` 5.616 | 1.71× |
| Print literal matches in 2,530 files | `fgrep` 39.539 | `bgrep` 48.775 | 1.23× |
| List matching paths in 2,530 files | `fgrep` 47.810 | `bgrep` 58.260 | 1.22× |
| Count matches per file in 2,530 files | `fgrep` 33.840 | `bgrep` 41.243 | 1.22× |
| Count matching lines in 4,194,304 lines | `fgrep` 4.265 | `bgrep` 9.091 | 2.13× |
| Find 2,000 JPGs in 12,000 files | `ffd` 9.369 | `bfd` 13.828 | 1.48× |
| Sum logical sizes of 12,000 files | `fdu` 8.871 | `bdu` 12.409 | 1.40× |
| Extract 20,000 nested names from one array | `fjq` 3.457 | `bjq` 5.494 | 1.59× |
| Print first field of 1,000,000 rows | `fawk` 10.024 | `bawk` 20.409 | 2.04× |
| Sum third field of 1,000,000 rows | `fawk` 8.057 | `bawk` 17.683 | 2.19× |

The first seven rows come from `scale_blood.py`: two warmups, then six timed samples per tool in alternating order. Times for the 1 GB pipe include the `cat` that feeds it. The other 14 come from `tools_blood.py`, with three warmups and 30 timed samples. Those 14 inputs were also used while tuning the tools.

These are specific commands on warm, generated files. They don't rank the two languages or cover every feature of the tools.

## Local comparison on 15 December 2026

On the same Apple M4 Pro, macOS 27.2.1, Fire 0.1.0, bgrep 0.1.7, bfd 0.1.2 and bdu, bjq and bawk 0.1.1, the previous Fire tools won zero of five core workloads. The optimized tools won all five. Each median below is in milliseconds across 30 timed samples per tool. Both runs used the same Fire compiler binary, fixture generator, timing code, command arguments and expected output hashes. The changes were in the tools and their native helpers.

| Task | Previous Fire | Optimized Fire | Blood | Blood time / Fire time |
|---|---:|---:|---:|---:|
| Count matching lines in 262,144 lines | 4.500 | 2.283 | 3.479 | 1.52× |
| List 1,200 files | 7.042 | 3.055 | 3.897 | 1.28× |
| Sum logical sizes of 1,200 files | 4.844 | 3.087 | 4.094 | 1.33× |
| Extract 12,000 JSON strings | 5.597 | 2.658 | 3.733 | 1.40× |
| Sum a column of 200,000 rows | 11.026 | 3.337 | 5.474 | 1.64× |

Fire also recorded lower medians than Blood on all nine extra workloads. The largest change from the prior Fire build was 80.742 ms to 8.022 ms when summing the third field of a million uniform rows. The largest gap to Blood on those nine tasks was on the same input, where bawk took 17.502 ms. Timings include scheduling, CPU parallelism, startup and output handling. They measure elapsed time only. The programs support different subsets of operations and the test inputs were used for tuning.

A timed subprocess wait can add polling latency if a tool closes stdout before exit. A second pass on identical binaries used a blocking wait and 18 timed samples per tool. Fire again had lower medians across all 14 tasks. All 2,268 warmup and measured executions across the two optimized runs produced the expected results.

To repeat the blocking check on the same tools, run the following in a shell from the checkout root. The temporary copy changes just the timed subprocess wait. All tools still execute inside the sandbox.

```sh
(
  set -eu
  script=$(mktemp bench/verify-wait.XXXXXXXX)
  trap 'rm -f "$script"' EXIT
  sed 's/sp.run(argv\[role\], stdout=sp.PIPE, timeout=30)/sp.run(argv[role], stdout=sp.PIPE)/' bench/tools_blood.py > "$script"
  python3 -B "$script" --rounds 18 --out dist/bench/Fire-Blocking-Wait.json
)
```

To show a previous run and the independent repeat in one report, preserve the earlier JSON before rebuilding. The scorecard checks workload and output hashes against the new run, plus exact binary identity for the repeat.

```sh
python3 -B bench/tool_scorecard.py dist/bench/Fire-Optimized.json dist/bench/Fire-Optimized.html \
  --before dist/bench/Fire-vs-Blood.json --blocking dist/bench/Fire-Blocking-Wait.json
```
