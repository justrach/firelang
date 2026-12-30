# Apple Silicon conformance · December 29–30, 2026

**Both file finders passed all seven four-worker searches.** Fire matched the reference on 44 of 44 primary queries and Blood on 41. The Mac was too busy after the run for a speed comparison.

[Fire 671eee0e](https://github.com/justrach/firelang/commit/671eee0e2f6a19bbb6139c0ce77f64bc4c055f7f) ran against the five [Blood dev 511b4814](https://github.com/anomalyco/blood/commit/511b48144ad394609ab30966a22494cd4294d066) tools built from source on a virtual Apple M1 running macOS 26.7.3. The host had three logical CPUs. Both file finders requested four workers. All other primary tests used one. Both the branch and executable hashes were verified at launch, December 29 at 23:26 UTC. Blood has since advanced.

| Tool pair | Workers each | Fire matched | Blood matched |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |
| **Total** | | **44/44** | **41/44** |

Blood differed on `awk-csv-group`, `awk-count-key`, `awk-log-stats`.

The [measurement job](https://github.com/justrach/firelang/actions/runs/52629945757) failed. The opening window passed with 91% minimum and 96.5% median idle. The closing window recorded 87% and 94.5%, below the 90% and 95% thresholds. Each window used six five-second samples. The timing results are excluded.

## Extra queries

Both tools matched all three four-worker disk usage checks, four recursive definition lookups and six extra awk cases. Fire matched the host on seven single-worker file searches where Blood differed. Both grep implementations returned the expected lines in a different order on the two broad recursive searches. The exact byte check failed for both. Only parallel file searches permit sorting. Including these 22 extra queries, Fire matched 64 of 66 and Blood matched 54.

## Records

The [earlier run](https://github.com/justrach/firelang/actions/runs/52624156808) discarded four stale builds before any timings. In this run, the first two builds failed their live branch checks with exit 76. The third build supplied all four reports. Each query used the same held-out inputs for both tools. The harness checked output and exit status before timing and after each launch. The fileless awk loop is outside the comparison.

[Output hashes and exit codes](checks.json) · [Branch and CPU checks](preflight.json) · [Host and compiler](verification.txt) · [Corpus manifest](manifest.json) · [Proof modes, runtime symbols and libraries](preflight-disclosures.txt)

The five programs use checked Fire. The runtime calls are unproved. The [native regression suite](https://github.com/justrach/firelang/actions/runs/52627803115) and [package rehearsal](https://github.com/justrach/firelang/actions/runs/52629114875) passed for aea2ef7f. The source change from that commit to this measurement added a choice of Mac test image for the stream editor and updated documentation. The [stream editor](../../../examples/tools/fsed.md) runs separately.
