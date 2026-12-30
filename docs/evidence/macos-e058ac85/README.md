# Fire on macOS · December 30, 2026

**Fire matched 44/44 primary queries and Blood matched 41/44 on both Macs.** Both file finders passed 7/7 with four workers. Neither Mac met the conditions for reporting a speed comparison. The [quiet Mac issue](https://github.com/justrach/firelang/issues/149) remains open.

[Changes and platform checks](changes.md) · [Regression tests](https://github.com/justrach/firelang/actions/runs/52690559470) · [Linux code generation](https://github.com/justrach/firelang/actions/runs/52690559457) · [Portable Fire](https://github.com/justrach/firelang/actions/runs/52690559354)

## Apple M3 Ultra · correctness

[Fire e058ac85](https://github.com/justrach/firelang/commit/e058ac854a76c1a3e5cf110a5927000f53892047) and five programs rebuilt from [Blood dev 14bf0f5d](https://github.com/anomalyco/blood/commit/14bf0f5d5df494967fcf631625e3d7cf2d4e6755) ran on a 28-core M3 Ultra with macOS 27.0. The live branch and all five Blood executable hashes matched at 06:45:26 and 06:48:22 UTC. We compared exact output and exit codes, sorting only unordered parallel file searches.

| Tool pair | Workers each | Fire matched | Blood matched |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |
| **Total** | | **44/44** | **41/44** |

Blood differed on `awk-csv-group`, `awk-count-key`, `awk-log-stats`.

With 22 supplementary queries, Fire matched **64/66** and Blood matched **54/66**. This check collected no timings. The [full results](fresh.json) include arguments, failures, build information and the public corpus manifest. The [branch checks](fresh-verified.txt) bracket the comparisons. The [runtime disclosures](disclosures.txt) list imported functions and linked libraries.

Both implementations differed from the reference on the two broad four-worker recursive grep queries. Blood also differed on all seven single-worker file searches. We excluded the fileless awk control.

In the [timing attempt](cpu.json), the Mac rejected all **48** opening windows across four successive source builds. The highest median was **81.5%** idle. Each build became stale while the Mac was waiting. Timing never started. The log omits local paths from the sampler command.

The [untimed rebuilds](builds.json) used the same public inputs. Blood advanced before the first comparison and during the second. We completed the third with the same live tip on both sides of the check.

## Hosted Apple M1 · timing excluded

The [hosted run](https://github.com/justrach/firelang/actions/runs/52690570762) used the same [public inputs](hosted/manifest.json) on macOS 26.7.3. Four workers shared three logical CPUs. The first build became stale before launch. The runner verified [Blood dev 9613198f](https://github.com/anomalyco/blood/commit/9613198f36a4ba2cc05d039bf3c8850a9cae1166) and all five executable hashes at 06:19 UTC. The same queries passed and failed as on the M3 Ultra. For both four-worker grep failures on the M1, the line contents and counts were identical to the reference but the order differed. Both results failed the byte comparison.

We require six five-second CPU observations per window, a minimum idle percentage of 90% and a median of 95%. Both windows must pass. The closing window failed. We excluded the entire session and did not rerun it.

| CPU window | Minimum idle | Median idle |
| --- | ---: | ---: |
| Opening | 91% | 96% |
| Closing | 9% | 32.5% |

[Output checks](hosted/checks.json) · [Source builds and CPU log](hosted/preflight.json) · [Host and verification](hosted/verification.txt) · [Runtime disclosures](hosted/preflight-disclosures.txt)
