# Fire on Apple Silicon · December 30, 2026

**Fire led in four of five pairs.** At four workers, `ffd` matched all seven reference outputs and beat `bfd` once. Across the seven searches Fire took 5.8% longer. The five-win release condition is still open.

## Apple M1 · macOS 15.8.3

[Fire 88a2fbc3](https://github.com/justrach/firelang/commit/88a2fbc3a0bd90c473ee016c48ea594e12a46786) and five tools built from [Blood dev 55bb07d2](https://github.com/anomalyco/blood/commit/55bb07d2e971cada18038dd1e396a047e9a46d66) ran on a virtual Mac with **three logical CPUs**. Both file finders requested four workers. The live branch and the hashes of all five Blood binaries were verified at launch on December 30, 2026 at 08:33:11 UTC. The branch has since advanced. These CPU results apply to that build and host.

### Primary comparisons

| Tool pair | Workers | Fire correct | Blood correct | Fire faster | Blood time / Fire time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ffd` / `bfd` | 4 | 7/7 | 7/7 | 1/7 | 0.9452× |
| `fdu` / `bdu` | 1 | 3/3 | 3/3 | 2/3 | 1.0165× |
| `fgrep` / `bgrep` | 1 | 12/12 | 12/12 | 9/12 | 1.1005× |
| `fjq` / `bjq` | 1 | 11/11 | 11/11 | 11/11 | 2.0612× |
| `fawk` / `bawk` | 1 | 11/11 | 8/11 | 5/8 | 1.3256× |

**Above 1× favors Fire.** For each matching query we divided the median Blood time by the median Fire time, then took the geometric mean across queries. Fire won 28 of the 41 eligible primary comparisons. The small lead in disk usage may vary on another machine.

The [comparison workflow](https://github.com/justrach/firelang/actions/runs/52709417527) failed its overall correctness check. Fire matched 44/44 primary queries and Blood matched 41/44. Blood differed on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. Across all 66 queries Fire matched 64 and Blood matched 54. The harness discarded timings whenever either tool failed.

### Four-worker file search

| Search | Fire median | Blood median | Blood / Fire |
| --- | ---: | ---: | ---: |
| `fd-default` | 160.25 ms | 158.48 ms | 0.9890× |
| `fd-unrestricted` | 141.66 ms | 136.84 ms | 0.9659× |
| `fd-extension` | 148.13 ms | 131.16 ms | 0.8854× |
| `fd-symlinks` | 140.50 ms | 133.80 ms | 0.9524× |
| `fd-regex` | 152.13 ms | 134.90 ms | 0.8868× |
| `fd-glob` | 145.45 ms | 136.47 ms | 0.9383× |
| `fd-type-depth` | 28.42 ms | 28.58 ms | 1.0058× |

The largest gaps were on extension and regular expression searches. The only Fire win was the depth-limited file type search, by 0.16 ms.

### Additional comparisons

| Tool pair | Workers | Fire correct | Blood correct | Fire faster | Blood time / Fire time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ffd` / `bfd` | 1 | 7/7 | 0/7 | — | — |
| `fdu` / `bdu` | 4 | 3/3 | 3/3 | 3/3 | 1.0507× |
| `fgrep` / `bgrep`, broad searches | 4 | 0/2 | 0/2 | — | — |
| `fgrep` / `bgrep`, definitions | 4 | 4/4 | 4/4 | 4/4 | 1.0584× |
| `fawk` / `bawk` | 1 | 6/6 | 6/6 | 6/6 | 1.5570× |

Both tools produced the expected lines in a different order for `grep-tree-list` and `grep-tree-lines`. Neither passed the byte comparison. All four definition searches produced nonempty results. They answer a separate question from the two broad recursive searches in [#149](https://github.com/justrach/firelang/issues/149). Blood also missed all seven single-worker file searches.

### Measurement checks

The five [differential suites](https://github.com/justrach/firelang/tree/88a2fbc3a0bd90c473ee016c48ea594e12a46786/bench/dropin) passed before timing. [bench_normalized.py](https://github.com/justrach/firelang/blob/88a2fbc3a0bd90c473ee016c48ea594e12a46786/bench/dropin/bench_normalized.py) ran two warmups and six timed fresh processes per tool and query on held-out public inputs in the C locale. It checked exit codes and stdout, sorting only unordered parallel file search results. The fileless `awk-loop` control is excluded throughout.

Each CPU check used six five-second samples and required at least 90% idle in every sample and 95% at the median. Opening idle was 95% minimum and 97.5% median. Closing idle was 90% minimum and 95% median. The [macOS 26 run](https://github.com/justrach/firelang/actions/runs/52702261385) and the physical M3 Ultra did not reach qualifying opening windows. Neither contributed times.

The tools use checked Fire with the existing OS runtime. External calls remain outside the proofs. No Metal acceleration was used.

[One worker](held-1.json) · [Four workers](held-4.json) · [Definition searches](grep-definitions.json) · [Everyday awk](everyday-awk.json) · [Public inputs](manifest.json) · [Builds and CPU log](run.json) · [Checks at launch](verification.txt) · [Runtime imports and linked libraries](disclosures.txt)

On the M3 Ultra, a fresh build of [Blood dev d2dadbdd](https://github.com/anomalyco/blood/commit/d2dadbdd3ae3366183bf00401e00e6e21c953bc1) matched the live branch and executable hashes before and after an untimed comparison at 08:57:28 and 08:59:35 UTC. Fire matched 44/44 primary queries and Blood matched 41/44. The same additional queries failed. This check provides no new speed measurements. [Commands and output hashes](m3.json) · [Live branch checks](m3-verified.txt) · [M3 runtime symbols](m3-disclosures.txt)

Two later builds, [`00567c17`](https://github.com/anomalyco/blood/commit/00567c177446208fdb4c43b69aabffc8af2b0598) and [`a0513074`](https://github.com/anomalyco/blood/commit/a0513074d116af05ca0e4b349a6ab37ba7d0f78c), produced the **same five executable hashes** as `d2dadbdd` on the M3 Ultra. Each matched the live branch at the start. The branch advanced during each comparison, most recently to `a84ea2d2`. The same 66 queries passed or failed in all three comparisons. These [untimed snapshots](snapshots.json) are separate from the M1 timings.

## Changes and follow-up

* [File search](https://github.com/justrach/firelang/commit/ff2f917acee8b00db8557fae12af7bbc4439cac5) finishes successful empty listings early. Workers can continue reading APFS entry counts when a batch matches the original listing and saves a descent.
* [Fixed-string grep](https://github.com/justrach/firelang/commit/7b6ec35c082a4b50f019777a9f649c40cd758b5a) can emit a confirmed literal for `-F -o` without a second search. The approach draws on [Blood's exact matches](https://github.com/anomalyco/blood/blob/5724a54d76cceb309858419f24739f604f5f4a21/apps/bgrep/search/literal.blood#L692-L703).
* [Stream editing](sed/README.md) now preserves more GNU sed captures across repeated alternatives. All seven public inputs matched both Mac references. The closing CPU check excluded all sed timings.

[Regression tests](https://github.com/justrach/firelang/actions/runs/52702242648) · [Portable Fire](https://github.com/justrach/firelang/actions/runs/52702242645) · [Linux code generation](https://github.com/justrach/firelang/actions/runs/52702242599)
