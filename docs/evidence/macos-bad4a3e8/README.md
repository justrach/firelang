# Apple Silicon measurements · December 29, 2026

**Four tool pairs favored Fire on matching outputs. At four workers, `ffd` took 4.6% longer than `bfd` and lost all seven searches.** Fire matched 44/44 primary queries. Blood matched 41/44. This run does not satisfy the release target.

[Fire bad4a3e8](https://github.com/justrach/firelang/commit/bad4a3e8ac6738ea90fdf2e232c147c68d553dce) and all five tools from [Blood dev a3b8b397](https://github.com/anomalyco/blood/commit/a3b8b3978366cb978d1543f29c82602cb42e3053) ran on a virtual Apple M1 with **three logical CPUs** and macOS 26.7.3. Both file finders requested four workers, so they shared fewer CPUs than workers. These results describe that host. Blood matched the live branch and the five binary hashes at launch on December 29, 2026 at 20:54:17 UTC. The branch has since moved.

### Primary comparisons

| Tool pair | Workers | Fire correct | Blood correct | Fire faster | Blood time / Fire time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ffd` / `bfd` | 4 | 7/7 | 7/7 | 0/7 | 0.9561× |
| `fdu` / `bdu` | 1 | 3/3 | 3/3 | 2/3 | 1.0235× |
| `fgrep` / `bgrep` | 1 | 12/12 | 12/12 | 11/12 | 1.1256× |
| `fjq` / `bjq` | 1 | 11/11 | 11/11 | 11/11 | 2.1478× |
| `fawk` / `bawk` | 1 | 11/11 | 8/11 | 5/8 | 1.3047× |

Each ratio is the geometric mean of the per-query Blood median divided by the Fire median. **Above 1× favors Fire.** The win count covers only queries where both tools matched the reference. Each query had two warmups and six timed fresh processes per program on held-out public inputs. This is a single session. The small leads in disk usage and recursive definition searches may vary on another run.

The [workflow](https://github.com/justrach/firelang/actions/runs/52605278873) failed its overall correctness check. The CPU windows qualified, with 92% minimum and 95.5% median idle before timing and 94% minimum and 96% median afterward. Each used six five-second samples, with thresholds of 90% minimum and 95% median. The harness recorded no candidate times for mismatches. Blood differed on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. The standalone `awk-loop` microbenchmark is excluded throughout.

### Additional comparisons

| Tool pair | Workers | Fire correct | Blood correct | Fire faster | Blood time / Fire time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ffd` / `bfd` | 1 | 7/7 | 0/7 | — | — |
| `fdu` / `bdu` | 4 | 3/3 | 3/3 | 2/3 | 1.0180× |
| `fgrep` / `bgrep` | 4 | 0/2 | 0/2 | — | — |
| `fgrep` / `bgrep` | 4 | 4/4 | 4/4 | 3/4 | 1.0217× |
| `fawk` / `bawk` | 1 | 6/6 | 6/6 | 6/6 | 1.5397× |

The four-worker grep rows cover two broad recursive queries followed by four definition lookups. Both tools returned the expected lines in a different order on the two broad queries. Both failed the exact-byte comparison. Only unordered parallel file search allows sorting. All seven single-worker Blood file searches differed from the host. The last row contains six additional everyday awk queries.

### Four-worker file search

| Search | Fire median | Blood median | Blood / Fire |
| --- | ---: | ---: | ---: |
| `fd-default` | 238.39 ms | 234.45 ms | 0.9835× |
| `fd-unrestricted` | 259.67 ms | 215.24 ms | 0.8289× |
| `fd-extension` | 234.11 ms | 225.37 ms | 0.9627× |
| `fd-symlinks` | 230.55 ms | 228.59 ms | 0.9915× |
| `fd-regex` | 234.22 ms | 230.35 ms | 0.9835× |
| `fd-glob` | 234.39 ms | 228.44 ms | 0.9746× |
| `fd-type-depth` | 21.10 ms | 20.65 ms | 0.9789× |

[Four workers](held-4.json) · [One worker](held-1.json) · [Definition lookups](grep-definitions.json) · [Everyday awk](everyday-awk.json)

[Build and CPU records](run.json) · [Host and binary checks](verification.txt) · [Corpus manifest](manifest.json) · [Proof modes, runtime symbols and libraries](disclosures.txt)

Three earlier source builds went stale before timing. Only the fourth produced samples. The five Fire binaries passed their differential suites before the benchmark. Fire checks the program source and treats its runtime calls as foreign axioms. The linked-symbol disclosure identifies those dependencies.
