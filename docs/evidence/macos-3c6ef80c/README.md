# Directory walks and GNU sed on Apple Silicon

**Fire matched all 44 primary queries. Blood matched 41. Neither Mac qualified for a speed comparison.** Both file finders matched seven of seven queries with four workers. [Issue #149](https://github.com/justrach/firelang/issues/149) remains open.

[Fire 3c6ef80c](https://github.com/justrach/firelang/commit/3c6ef80c55f866d62a35a29984d763c479fb2d14) lets parallel `ffd` workers skip confirmed empty APFS directories in smaller sibling groups. The directory itself still appears when it matches. `fdu` copies consecutive directory and hardlink records together. It keeps the original order and checks filters and filesystem boundaries individually. See the [filesystem assumptions](../../native-cli-runtime.md) for cases where a count is unknown or changes during a walk.

## Five tools · December 30, 2026

The three checks below used the same public [input manifest](hosted/manifest.json). Each tool must match the host reference's output and exit status. Only parallel file search allows sorting the two listings. The fileless `awk-loop` control is excluded.

| Tool pair | Workers each | Fire matched | Blood matched |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |
| **Total** | | **44/44** | **41/44** |

Blood differed on `awk-csv-group`, `awk-count-key`, `awk-log-stats`.

### M3 Ultra with 28 logical CPUs

We built all five programs from [Blood dev 1147dfd9](https://github.com/anomalyco/blood/commit/1147dfd94b430f32570260d816b2a4e47ca49df1) on macOS 27.0. The best median idle reading across four opening windows was 77%. We ran the output checks without timing.

After Blood advanced, we rebuilt from [dev 5ef84b09](https://github.com/anomalyco/blood/commit/5ef84b095e291cbdfd22fcb68bb6727911fd5e90) and compared with [Fire d2e87c20](https://github.com/justrach/firelang/commit/d2e87c20697b51a07a1984a3b016d4da7fd2f5a2). We verified the live branch and all five executables before and after each comparison. On this Mac, all ten executable hashes were unchanged between checks. The Fire revision changed only the stream editor and its tests.

Including the 22 supplementary queries, Fire matched 64/66 and Blood 54/66 on both checks. Both differed on `grep-tree-list` and `grep-tree-lines` with four workers. Blood also differed on all seven single-worker file searches.

[First check](local.json) · [Branch checks](verified.txt) · [CPU log](idle.json) · [New tip](fresh.json) · [New branch checks](fresh-verified.txt) · [Tool hashes](tools.sha256) · [Runtime disclosures](disclosures.txt) · [Compilation targets](targets.txt)

### Hosted M1 with three logical CPUs

The [macOS 26.7.3 run](https://github.com/justrach/firelang/actions/runs/52670090499) verified Blood dev 1147dfd9 at launch at 03:37 UTC. Four search workers shared the three CPUs. The run failed the closing CPU check and three Blood output checks. Each window requires six five-second observations with at least 90% idle throughout and a median of at least 95%.

| Window | Minimum idle | Median idle |
| --- | ---: | ---: |
| Opening | 94% | 96.5% |
| Closing | 6% | 8.5% |

We excluded all timings. The monitor at this revision recorded service categories only after failed opening windows. Padded process names could be grouped under `other`. These diagnostics have no effect on the CPU observations.

[Output checks](hosted/checks.json) · [Branch and CPU checks](hosted/preflight.json) · [Host and compiler](hosted/verification.txt) · [Runtime disclosures](hosted/preflight-disclosures.txt)

## Stream editor

The [stream editor run](https://github.com/justrach/firelang/actions/runs/52673051361) checked d2e87c20. GNU mode now keeps the earlier eligible capture when two copies of a repeated group end at the same byte. Some ambiguous groups still differ from GNU sed. See [compatibility limits](../../../examples/tools/fsed.md#compatibility-limits) for a reproducer and the Windows restrictions.

| Platform | Reference | Passed |
| --- | --- | ---: |
| macOS 26 ARM64 | [xPack GNU sed 4.9](sed/xpack.log) | 788/788 |
| macOS 26 ARM64 | [Apple sed](sed/apple.log) | 576/576 |
| Linux ARM64 | xPack GNU sed 4.9 and system sed | 787/787 each |
| Linux x64 | [GNU sed](https://github.com/justrach/firelang/actions/runs/52673051361/job/163012579912) | 787/787 |
| Windows x64 | [Smoke tests](https://github.com/justrach/firelang/actions/runs/52673051361/job/163012579913) | 13/13 |

The [hosted Mac](sed/idle.jsonl) and [M3 Ultra](sed/physical.json) each skipped timing after ten busy opening windows. The hosted timing step failed. Fire checks its source and trusts the imported runtime routines.

[Build hashes](sed/sha256.txt) · [Proof mode and imports](sed/fsed.axioms) · [Symbols](sed/fsed.nm) · [Libraries](sed/fsed.libraries)
