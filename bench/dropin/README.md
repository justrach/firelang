# Drop-In Conformance Suites & Normalized Benchmark

Strict differential conformance test suites and a held-out, non-uniform, matched-concurrency benchmark runner for the pure-Fire CLI drop-in replacements (`fdu`, `ffd`, `fgrep`, `fjq`, `fawk`).

## Conformance Suites

Each script takes a candidate binary path (or command name on `PATH`) on `argv[1]` and compares **stdout**, **stderr presence on errors**, and **exit code** byte-for-byte against the host reference tool with **zero custom flags** and **zero output-rewriting normalizers**. Line sorting is applied **only** where directory traversal order is inherently unspecified (`fd`, `du` multi-level/`-a`/`-d`, `grep -r`).

| Script | Reference Tool | Key Covered Semantics |
|---|---|---|
| `test_fdu.py` | `/usr/bin/du` (and `gdu` or Python GNU `-b` oracle) | `-s`, `-k`, `-a`, `-c`, `-d N`, `-b` apparent bytes (with dir `st_size`), multi-path args, `<size>\t<path>\n`, hardlink inode dedup, symlinks not followed, missing path exit `> 0`; default block size and the block-size environment variables of the host's `du` |
| `test_ffd.py` | `fd` | `-H`/`--hidden`, `-I`/`--no-ignore`, `-t f\|d\|l`, `-e ext` (excluding `foo.jpg.bak`), `-F`, `-g`, `-i`/`-s`/smart-case, `-d N`, `-p`, `.gitignore` + negation, regex, exit codes |
| `test_fgrep.py` | `/usr/bin/grep` | `-F` (1B/3B/12B/32B needles + >64 KiB lines), regex (`-E`/default), `-i`, `-v`, `-w`, `-x`, `-c`, `-l`, `-n`, `-o`, `-q`, `-m N`, `-A/-B/-C`, `-r`, `-e`, `--`, multi-file prefixing, stdin `-`, exit codes `0`/`1`/`2` |
| `test_fjq.py` | `/usr/bin/jq` | `-r`, `-c`, `-e`, `-s`, `-n`, `-S`, `null` on missing keys / out-of-range array indices (not exit 2), >2.5 MiB pretty mixed-key JSON, NDJSON streams, `\|`, `,`, `select`, `map`, `length`, `keys`, `type`, `has`, `{}`/`[]`, escapes & Unicode surrogates |
| `test_fawk.py` | `/usr/bin/awk` | `-F` (char & regex), `-v var=val`, `-f progfile`, multi-file `NR`/`FNR`, `BEGIN`/`END`, pattern-action, `$0..$NF`, `NF`/`FS`/`OFS`, floats/negatives/string-to-0 coercion, associative arrays + `for (k in a)`, `if`/`else`/`while`/`for`, `print`/`printf`, `length`/`substr`/`split`/`sub`/`gsub` |

### Self-Checking Against Host Reference Tools

```sh
python3 -B bench/dropin/test_fdu.py /usr/bin/du
python3 -B bench/dropin/test_ffd.py "$(command -v fd)"
python3 -B bench/dropin/test_fgrep.py /usr/bin/grep
python3 -B bench/dropin/test_fjq.py /usr/bin/jq
python3 -B bench/dropin/test_fawk.py /usr/bin/awk
```

Notes:
- **macOS `du -b`**: Stock `/usr/bin/du` lacks GNU `-b`. When `candidate` is `/usr/bin/du` itself and `gdu` is absent, `test_fdu.py` logs and skips `-b` cases while enforcing the strict Python GNU-`du -b` oracle (file/symlink/directory `st_size` + `(st_dev, st_ino)` hardlink dedup) for `fdu` and all other candidates.
- **`du` block size**: `fdu` follows the host's `du`: 512-byte blocks on macOS, 1024 on Linux. `test_fdu.py` reruns the default, `-s -c` and `-k` cases under `BLOCKSIZE` and, against GNU `du`, `POSIXLY_CORRECT`, `DU_BLOCK_SIZE` and `BLOCK_SIZE`, and compares the bytes as printed.
- **GNU `du` 9.2 or newer**: Since coreutils 9.2, `du -b` counts zero bytes for a directory itself. `fdu` does the same on Linux, so the `-b` cases fail against an older GNU `du`.
- **`mawk`**: Run with options but no program, `mawk` 1.3.4 exits `0`; other awks exit non-zero. `test_fawk.py` accepts exit `0` from the reference only for `missing program` and only when it identifies itself as `mawk`. `fawk` must still fail there.
- **`fgrep` vs `rg`**: `fgrep` targets POSIX/GNU `grep` semantics (`/usr/bin/grep`). If `/opt/homebrew/bin/rg` is passed to `test_fgrep.py`, grep-only colliding flags (`-E` encoding vs ERE, `-r` replace vs recursive, zero-count `-c`, multi-file `<stdin>` prefix) are explicitly skipped and logged; `fdu`/`fgrep` candidates run 100% of cases with zero skips.

### Real-World & Differential Fuzz Suite (`test_realworld_fuzz.py`)

`test_realworld_fuzz.py` tests all five binaries against **non-hand-crafted** real files (every tracked `.json` file in this checkout incl. `package-lock.json` and `results_macos_arm64.json`, `/etc/passwd`, live `git log -n 300` across `\t`/`,`/`:`/`|`, repo markdown/source files, and repo directories) plus seeded randomized differential fuzzing (nested JSON/NDJSON with duplicate keys & UTF-8/escapes, arbitrary-`FS`/`RS` AWK tables incl. control bytes & >1,200 unique keys & all `len % 8` residues, UTF-8 & >64 KiB line grep corpora, and nested directory trees with `.gitignore` negations, symlinks, and cross-directory hardlinks):

```sh
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools --seed 20261219
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools --seed 99991
python3 -B bench/dropin/test_realworld_fuzz.py --tools-dir .fire-build/tools --quick
```

Results on `.fire-build/tools` (0 failures across every run; `2,037` cases/seed in `~17s`, `739` quick in `~7s`):
- `fjq`: `137 real + 728 fuzz = 865` cases/seed (exact match vs `/usr/bin/jq` on all tracked repo JSON and valid fuzz docs; explicitly checks `fjq`'s strict RFC 8259 rejections on `01`/`-01`/`1.`/`.5`/`NaN`/`Infinity` and fail-fast exit `5` on mid-stream NDJSON/single-doc runtime filter errors, whereas `/usr/bin/jq` accepts those extensions and continues past mid-stream NDJSON errors).
- `fawk`: `31 real + 481 fuzz = 512` cases/seed (exact match vs `/usr/bin/awk`).
- `fgrep`: `50 real + 100 fuzz = 150` cases/seed (exact match vs `/usr/bin/grep`).
- `ffd`: `64 real + 180 fuzz = 244` cases/seed (exact match vs `fd -j 1`).
- `fdu`: `56 real + 210 fuzz = 266` cases/seed (exact match vs `/usr/bin/du` and GNU `du -b` oracle; on cross-directory hardlink trees, non-summary modes assert exact `<size>\t<path>\n` format, directory set, non-hardlink file sizes, single-count hardlink inode dedup, and root `.`/`total` because `readdir` and `fts_read` order differ on which sibling link is credited first).

## Normalized Benchmark Runner

`bench/dropin/bench_normalized.py` generates **held-out, non-uniform** fixtures on each run (seeded via `--seed`):
- **Access logs (`awk`)**: variable-width tab-delimited rows with variable URL lengths, query strings, non-numeric `"-"` sizes, and negative/float latencies.
- **Multi-MB JSON & NDJSON (`jq`)**: >2.5 MiB pretty-printed mixed-key-order JSON with optional nested objects/escapes/UTF-8 plus streaming NDJSON.
- **Mixed source corpus (`grep`/`rg`)**: `.fire`/`.rs`/`.py`/`.c`/`.md` files with varying line lengths, short + long literals, and ERE regexes.
- **Nested tree (`fd` & `du`)**: `.git` + nested `.gitignore` negations, hidden entries, symlinks (file/dir/broken), cross-directory hardlinks, and varied file sizes.

Concurrency defaults to `--threads 1` (single-threaded parity: `rg -j 1`, `fd -j 1`, 1v1 `awk`/`jq`/`du`), and `rg` is always passed `--no-config`.

```sh
# Reference baseline smoke check (no candidate binaries required)
python3 -B bench/dropin/bench_normalized.py --reference-only --quick

# Compare pure-Fire drop-in binaries at matched 1-thread parity
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --threads 1

# Optional 3-way comparison adding Blood drop-in binaries (--blood-dir DIR)
python3 -B bench/dropin/bench_normalized.py --candidate-dir .fire-build/tools --blood-dir /tmp/blood-bin --threads 1 --rounds 6 --warmups 2 --seed 20261231 --out bench/dropin/results_macos_arm64.json
```

Passing `--blood-dir DIR` adds `bdu -j N`, `bfd -j N`, `bgrep --no-config -j N` (without `-E`, since ERE is default in `bgrep`/`rg`), `bjq`, and `bawk` with rotated 3-way round ordering; omitting `--blood-dir` preserves the original 2-way Fire vs reference mode. In addition to `du-posix-summary-k`, `du-posix-depth-c`, and `du-apparent-bytes`, the suite includes `du-posix-depth-k-c` (`-k -d 2 -c`) for exact 3-way 1K-block parity across `fdu`, `bdu -j 1`, and `/usr/bin/du`.

## Held-Out 3-Way Results (Apple Silicon, `--threads 1`, `--seed 20261231`)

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
- `du-apparent-bytes`: `bdu -j 1 -b -s` omits directory `st_size` (`062189df7f54…`) unlike GNU `du -b` / the Python oracle (`b555d41bc6ca…`; `gdu` is absent on this host).

### Candid Assessment

- **Parity**: Pure Fire matches reference/oracle SHA-256 on **17/17** workloads (`eq_ref: true` on all 16 timed host-reference workloads; oracle-verified on `du-apparent-bytes`) with zero output-rewriting normalizers (only unordered `for(k in c)`, `fd`, and `du -d` directory traversal lines are sorted). Blood matches on all **15/15** exact 3-way workloads (`du-posix-depth-k-c` gives exact 3-way 1K-block parity for `du -d 2 -c`).
- **Vs Host Reference (`--threads 1`)**: Pure Fire beats **16/16** timed host references (`1.08x`–`24.40x`): `fawk` `17.20x`–`24.40x` vs `/usr/bin/awk`, `fjq` `4.54x`–`7.01x` vs `/usr/bin/jq`, `ffd` `1.70x`–`4.59x` vs `fd -j 1`, `fgrep` `1.17x`–`1.48x` vs `rg -j 1`, and `fdu` `1.08x`–`1.17x` vs `/usr/bin/du`.
- **Vs Blood (`--threads 1`)**: On the 15 exact-parity 3-way workloads, pure Fire beats Blood on **12/15** (`1.01x`–`1.58x`, led by `jq-ndjson-construct` `1.58x`, `awk-access-coerce-regex` `1.37x`, `jq-pretty-sort-keys` `1.24x`, and `grep-short-literal-1t` `1.20x`), virtually ties on `awk-access-filter-sum` (`9.401` vs `9.387 ms`, unrounded `0.9986x`, displayed `1.00x`), and slightly trails (`0.97x`) on `grep-long-literal-1t` (`4.237` vs `4.095 ms`, `+0.142 ms`) and `fd-noignore-glob` (`4.887` vs `4.743 ms`, `+0.144 ms`). Pure Fire is also faster on both `diff*` `bdu` workloads (`1.10x` and `1.08x`).
- **Verification Gate (`d05db42`)**: Stripped `bootstrap/*.fire` `457,068` B (`< 524,288` B); `sh bootstrap/build.sh --seed` byte-identical stage 2 == stage 3; `runtime/os.c` `403` lines (`os.h` `134`, `float.c` `152`, `float.h` `24`, `heap.c` `220`); `./examples/tools/build.sh` plus `linux-arm64` and `linux-x64` cross-builds (`examples/tools/build_linux.sh`) succeeded for all 5 CLIs; conformance suites `192/192` passed (`fdu` 36, `ffd` 36, `fgrep` 51, `fjq` 42, `fawk` 27); `./firec code --demo-tools` and staged native `tools/portable/smoke.py` passed.
