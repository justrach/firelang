# Two Apple Silicon checks · December 30, 2026

**Fire matched all 44 primary queries on each Mac. Blood matched 41. Neither host qualified for a speed comparison.** Both file finders passed all seven searches with four workers. The release goal of five faster tools remains open.

Both Macs built all five tools from [Blood dev c816a996](https://github.com/anomalyco/blood/commit/c816a996a088017dea12f3ccbfe1c4534d9037bd). Both verified the branch and the five executable hashes. The [public input manifest](hosted/manifest.json) was identical. Each machine contributes its own results, with no pooling. Each comparison requires the expected exit status and output bytes. Only unordered four-worker file searches sort both sets of paths. The fileless awk loop is separate.

## Primary results on each Mac

| Tool pair | Workers each | Fire matched | Blood matched |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |
| **Total** | | **44/44** | **41/44** |

Blood differed on `awk-csv-group`, `awk-count-key`, `awk-log-stats`.

## M3 Ultra with 28 logical CPUs

[Fire fadd78be](https://github.com/justrach/firelang/commit/fadd78be78a5763dcafc5c1e12ed90cf18209809) ran on macOS 27.0. We verified Blood immediately before and after the untimed checks, at 01:28 and 01:30 UTC. The highest median idle reading in four opening windows was 81.5%. No timing process started.

The full 66 checks include 22 additional queries. Fire matched 64 and Blood matched 54. Both programs differed from the host on two four-worker recursive grep queries. Blood also differed on seven single-worker file searches. These results leave [the quiet Mac comparison](https://github.com/justrach/firelang/issues/149) open.

[Commands and results](local.json) · [Branch checks](verified.txt) · [CPU samples](idle.json) · [Build hashes](tools.sha256) · [Runtime disclosures](disclosures.txt) · [Compilation targets](targets.txt)

## Hosted M1 with three logical CPUs

[Fire 188c76af](https://github.com/justrach/firelang/commit/188c76af4f0d3a0fc4a2a37fc3010050f77cf147) ran on macOS 26.7.3. Four file search workers shared the three logical CPUs. The first Blood build went stale before launch. The second matched live dev at launch at 01:22 UTC. This revision precedes the [standalone compiler fix](https://github.com/justrach/firelang/commit/e859e053cd48231187242911a582f11c006e7c91) and the stream editor changes.

The [workflow](https://github.com/justrach/firelang/actions/runs/52648151942) failed. Each CPU check used six five-second samples and required at least 90% idle throughout with a median of at least 95%. The opening window had a minimum of 90% and a median of 96%. The closing window had a minimum of 61% and a median of 90.5%. All speed results are excluded.

[Output checks](hosted/checks.json) · [Branch and CPU checks](hosted/preflight.json) · [Host and compiler](hosted/verification.txt) · [Runtime disclosures](hosted/preflight-disclosures.txt)

## Stream editor

The [stream editor workflow](https://github.com/justrach/firelang/actions/runs/52653944358) checked [Fire fadd78be](https://github.com/justrach/firelang/commit/fadd78be78a5763dcafc5c1e12ed90cf18209809) independently. GNU mode now retains more eligible capture histories for repeated groups and backreferences. Some ambiguous patterns still differ from GNU sed. The [compatibility notes](../../../examples/tools/fsed.md#compatibility-limits) include a reproducer.

| Host | Reference | Passed |
| --- | --- | ---: |
| macOS 26 ARM64 | [xPack GNU sed 4.9.0-3](sed/xpack.log) | 773/773 |
| macOS 26 ARM64 | [Apple sed](sed/apple.log) | 576/576 |
| Linux x64 | [GNU sed](https://github.com/justrach/firelang/actions/runs/52653944358/job/162950590931) | 772/772 |
| Windows x64 | [Smoke tests](https://github.com/justrach/firelang/actions/runs/52653944358/job/162950590958) | 13/13 |

The [hosted Mac](sed/host.txt) skipped timing after ten [busy windows](sed/idle.jsonl). The Windows tests include rejection of shell commands and in-place edits. Fire checks the source and trusts the imported runtime routines.

[Build hashes](sed/sha256.txt) · [Proof mode and imports](sed/fsed.axioms) · [Symbols](sed/fsed.nm) · [Libraries](sed/fsed.libraries)
