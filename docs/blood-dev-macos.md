# Fire and Blood built from source on Apple Silicon

The main comparisons use an M3 Ultra with 28 logical CPUs and macOS 27.0. An earlier [hosted Mac](#hosted-mac-with-blood-dev-at-632b1b66) ran a smaller comparison on macOS 26. Each run identifies its exact Fire and Blood builds. Results can change with either project or the load on the Mac.

## Fire 88a2fbc3 on macOS 15

The [December 30 comparison](evidence/macos-88a2fbc3/README.md) used all five tools built from Blood dev at `55bb07d2`. Fire led in disk usage, text search, JSON and awk on comparable outputs. At four workers, file search matched all seven reference results and took 5.8% longer than Blood. The virtual M1 had three logical CPUs and passed both idle checks.

The M3 Ultra checked a newer Blood build at `d2dadbdd` without timing. On both Macs Fire matched 44/44 primary queries and Blood matched 41/44. Two additional broad recursive grep queries failed on output order for both tools. The [stream editor checks](evidence/macos-88a2fbc3/sed/README.md) cover GNU and Apple compatibility separately.

## Fire 3c6ef80c and d2e87c20 on Apple Silicon

The [directory and stream editor report](evidence/macos-3c6ef80c/README.md) covers smaller APFS directory groups in `ffd`, contiguous record copies in `fdu` and repeated GNU sed captures. Fire matched 44 of 44 primary queries and Blood matched 41. Both tools matched all seven file searches at four workers. The M3 Ultra missed the opening CPU threshold, and the hosted Mac missed the closing threshold. Neither run establishes which tool was faster.

The M3 Ultra built all five Blood tools from dev at `1147dfd9`, then rebuilt them from `5ef84b09`. Each pair of executables had identical SHA-256 hashes. The [second set of output checks](evidence/macos-3c6ef80c/fresh.json) includes the exact commands and hashes.

## Fire fadd78be and 188c76af on Apple Silicon

The [December 30 report](evidence/macos-fadd78be/README.md) compares two builds against the same source-built Blood dev revision, `c816a996`. On each Mac, both file finders passed all seven four-worker searches. Fire matched all 44 primary queries and Blood matched 41. The M3 Ultra never reached a quiet opening window. The hosted M1 missed the closing CPU threshold. Neither result qualifies for a speed comparison.

## Fire 671eee0e on macOS 26

The [hosted Mac report](evidence/macos-671eee0e/README.md) compares the earlier directory walkers with Blood dev at `511b4814`. Both file finders matched all seven searches at four workers. Fire matched all 44 primary queries and Blood matched 41. The closing CPU check failed, so there is no speed verdict for this build. The previous qualifying CPU comparison used an older implementation.

## Fire bad4a3e8 on macOS 26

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

[All tables, raw samples and runtime disclosures](evidence/macos-bad4a3e8/README.md)

## Fire 47b42524 on macOS 15

[Fire 47b42524](https://github.com/justrach/firelang/commit/47b42524) matched the host on **44 of 44** primary queries and [Blood dev 90f54879](https://github.com/anomalyco/blood/commit/90f548796c040390ffe1a1c014cf0e7f6e9341a4) matched 41. **No speed comparison qualified.** The [virtual M1 run](https://github.com/justrach/firelang/actions/runs/52570528962) passed 133,032 differential checks before building all five Blood tools from source. Three builds went stale before timing. The fourth matched the live branch and its executable hashes at launch.

| Programs | Workers each | Fire matched host | Blood matched host |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |

Blood differed on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. In additional checks, both four-worker recursive grep queries returned the right lines in a different order from the host for both tools. They failed the byte comparison. Blood also differed from the host in all seven one-worker file searches.

Before the first Blood build the host was already busy, with 88% minimum and 93% median CPU idle. The opening window passed at 90% minimum and 95% median. The closing readings were 94%, 94%, 94%, 99%, 94% and 99%. Their median missed the required 95%, so all four reports are excluded from speed comparisons.

[Four builds and CPU observations](evidence/macos-47b42524/run.json) · [Output checks](evidence/macos-47b42524/checks.json) · [Corpus manifest](evidence/macos-47b42524/manifest.json) · [Trust and linking disclosures](evidence/macos-47b42524/disclosures.txt)

A subsequent build on the M3 Ultra included [Blood’s updated bfd walk](https://github.com/anomalyco/blood/commit/bcb15e93818f1261f9b36cc3d7ded0980fe932cd). All five binaries were verified against [dev a8f4129e](https://github.com/anomalyco/blood/commit/a8f4129e52f0816bfa162a5bf941ed22ed2efa45) before and after the [66 local output checks](evidence/macos-47b42524/local.json). The primary counts above stayed the same. The highest preflight median was 70.5% idle, so timing never started. [Local proof and symbol disclosures](evidence/macos-47b42524/local-disclosures.txt)

## Fire c3d7d2dc and Blood dev ea26a5e1

On macOS 27, we built all five tools from [Blood dev ea26a5e1](https://github.com/anomalyco/blood/commit/ea26a5e16660c6da58dc2b3803fc2ce23dfb1186) and checked the live branch and executable hashes before running the held-out correctness checks. Fire matched all 44 primary queries. Blood differed on three awk queries. **We have no speed comparison for this pair.** Neither CPU observation window qualified for timing.

| Tool pair | Workers | Fire matched host | Blood matched host |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |

The [66 untimed checks](evidence/macos-c3d7d2dc/correctness.json) include other worker counts and additional source and awk queries. Both four-worker grep programs differed on the two broad recursive searches. In a diagnostic repeat the same records appeared in a different order, even between two executions of the reference. The original comparisons remain failures. Only parallel file-finder output allows sorting. With one worker, `ffd` matched all seven file searches byte for byte and `bfd` differed on all seven. See the [compiler and linker disclosures](evidence/macos-c3d7d2dc/disclosures.txt).

## Freshness checks on Fire 8247f17d

The [macOS 15 run](https://github.com/justrach/firelang/actions/runs/52438115747) passed 132,950 host checks. Eight additional comparisons needed features missing from the host `jq`. All five Blood tools were rebuilt from source on each of [four attempts](evidence/macos-8247f17d/preflight-52438115747.json). The first two builds were already stale when compilation finished. The third became stale while waiting for an idle host. The fourth reached a quiet window, but `dev` moved from `d5efada2` to `ea26a5e1` before the first command could run. These attempts produced no timings.

## Directory probes on Fire 21190de1

The [updated `ffd` walker](https://github.com/justrach/firelang/commit/3769f40e7567d65144432287a1d59497fc1f5805) checks exact names while classifying directory entries. Like [Blood's directory scan](https://github.com/anomalyco/blood/blob/7a9b9266f5f94bd7bc1d6673b16c8b03aa22ce1d/pkg/walk/raw_walk.blood#L216-L225), it distinguishes ignore files and repository markers from ordinary dotfiles. A `.gitignore` can still change how we handle its siblings. A `.gitignore2` alone no longer forces a second pass.

The [macOS 15 run](https://github.com/justrach/firelang/actions/runs/52434143590) passed 132,947 host checks, including 6,043 for `ffd`. The host version of `jq` limited eight more comparisons. Blood's `dev` branch moved during all four builds. The [freshness records](evidence/macos-21190de1/preflight-52434143590.json) show why the workflow stopped before timing any tools.

## Apple Silicon source builds on Fire c0eac523

The [macOS 15 run](https://github.com/justrach/firelang/actions/runs/52423034481) verified all five [Blood dev executables at 807f3844](https://github.com/anomalyco/blood/commit/807f38444ba8deef4e29935a552ee95e1afccbee) immediately before launch at 01:29 UTC on December 29. Fire matched 44 of 44 primary file queries and Blood matched 41. Both file finders matched all seven four-worker searches. Blood differed on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. Both passed the separate fileless control.

The virtual M1 had three logical CPUs. It passed the opening CPU check with a minimum of 95% idle and median of 97.5%. The closing window fell to 13% and 22.5%, below the required 90% and 95%. **All timings are excluded.** See the [host checks, inputs and idle trace](evidence/macos-c0eac523/results.json) and [Fire proof and symbol disclosures](evidence/macos-c0eac523/disclosures.txt).

The [macOS 26 run](https://github.com/justrach/firelang/actions/runs/52428096996) never started timing. Three builds were already stale at completion. The second build was current when it finished, but the Mac failed all four opening CPU checks before `dev` moved again. The [build records and CPU samples](evidence/macos-c0eac523/preflight-52428096996.json) show which commits each check saw.

Both hosts built Fire from the seed compiler. Each passed 132,945 differential checks across five tools. Eight additional comparisons were skipped because of limitations in the host version of `jq`.

### How the new build works

[Blood's release scripts](https://github.com/anomalyco/blood/blob/807f38444ba8deef4e29935a552ee95e1afccbee/tools/release-tarball-lib.sh#L151-L170) support reusing a staged database. The [Fire comparison workflow](https://github.com/justrach/firelang/commit/c0eac523) loads the standard library, packages and five apps together once. Each worker then compiles in a private copy of the workspace and database. A new checkout starts from scratch. The build still verifies the pinned seed, tool versions and signatures, and checks the live commit and all five executable hashes before timing.

On an M3 Ultra running macOS 27, we built Blood `807f3844` twice with seed `v0.0.26` and two build workers. Each signed executable from the new method was byte-identical to its counterpart from an independent single-app workspace. The hosted Mac produced different hashes, so this equivalence check applies only to the local pair. See the [two build records](evidence/macos-c0eac523/m3-builds.json) and [reproduction steps](../bench/dropin/README.md#build-blood-from-source-on-apple-silicon-or-linux-x64).

## Fire ef67b964 on Apple Silicon

On **macOS 27** and **macOS 15**, Fire matched all 44 primary file queries and Blood matched 41. Both file finders passed all seven four-worker searches. Neither Mac qualified for a speed ranking.

| Primary file queries | Workers | Fire matched host | Blood matched host |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |

Both Macs built [Fire ef67b964](https://github.com/justrach/firelang/commit/ef67b9648c59578ffcf4d548f2cac7a8d2ed9b02) with the seed-built compiler and all five Blood tools directly from source. Each executable had one hard link. Fire passed 132,945 applicable host comparisons on each machine. The hosted Macs skipped eight additional jq comparisons because of the installed jq version. The local audit passed 116 checks, including 80 Lean files. All [regression tests](https://github.com/justrach/firelang/actions/runs/52396103205) passed.

### What qualified on each Mac

- **M3 Ultra, macOS 27.0.** We verified [Blood dev at 4bb76f47](https://github.com/anomalyco/blood/commit/4bb76f471dca6fc12da8252fc95972fd257b4cf1) and all five hashes at 22:12 UTC on December 28. This Mac was busy, so the comparison checked output and exit status with zero timed rounds. See the [output hashes and build records](evidence/macos-ef67b964/m3-ultra-parity.json) and [trust report](evidence/macos-ef67b964/m3-ultra-disclosures.txt).
- **Virtual M1, macOS 15.8.3, three logical CPUs.** The [release image run](https://github.com/justrach/firelang/actions/runs/52396116831) discarded a stale build, then verified [Blood dev at b50cd0cb](https://github.com/anomalyco/blood/commit/b50cd0cb5dcf8ec8863dda5ceb5455635fd269f3) and all five hashes at 22:38 UTC on December 28, just before launch. The required minimum and median idle percentages were 90% and 95%. The opening window reached 90% and 95%. The closing window reached 89% and 96%. We excluded all timings. See the [idle trace, inputs and output checks](evidence/macos-ef67b964/results.json) and [trust report](evidence/macos-ef67b964/disclosures.txt).
- **Virtual M1, macOS 26.7.3.** The [first](evidence/macos-ef67b964/preflight-52407618696.json) and [second](evidence/macos-ef67b964/preflight-52413823920.json) runners passed the Fire suites. Across eight Blood builds, three revisions were stale by the end of the build. Five passed the initial freshness check but became stale while waiting for a quiet Mac. None of the 36 idle windows passed. No benchmark launched.

### Other output checks on macOS 15 and 27

Blood missed `awk-csv-group`, `awk-count-key` and `awk-log-stats` in the primary comparison. Both passed the fileless control and six additional everyday awk programs.

With one worker, Fire matched all seven file searches byte for byte and Blood differed on all seven. Only unordered parallel file lists were sorted. With four workers, both tools matched all three disk usage cases and all four definition lookups. Both missed the two broad recursive grep queries. The macOS 15 diagnostics confirmed the same lines and multiplicities in a different order. Those rows failed byte comparison.

### What changed in file search

- [Directory reads](https://github.com/justrach/firelang/commit/ab21b568) can clear a word of padding in one operation when the output buffer has room. Near the boundary they clear only the exact padding. A test checks the bytes just beyond the declared capacity.
- [Filename filtering](https://github.com/justrach/firelang/commit/8b81e9a6) selects the regex transition table once per directory. A checked theorem covers the flags for possible output and names that still need matching.
- [Comparison reports](https://github.com/justrach/firelang/commit/ef67b964) record hard link counts for the executables. On the development trees, an extra hard link changed system CPU time even when the executable hash stayed the same.

## Release image comparison on Fire 8063d481

**Both file finders matched all seven four-worker searches. The closing CPU check failed, so there is no speed ranking.** The [December 28 run](https://github.com/justrach/firelang/actions/runs/52372416944) used the release image, macOS 15.8.3 on a virtual M1 with three logical CPUs. It built all five Fire tools with the seed-built compiler and all five Blood tools from source. The workflow verified [Blood dev at 06ab12b3](https://github.com/anomalyco/blood/commit/06ab12b3345ee3dc450ef90ba7fc3694b492ad19) and all five executable hashes at 20:30 UTC, immediately before launching the comparison.

| Primary comparison | Workers | Fire matched host | Blood matched host |
| --- | ---: | ---: | ---: |
| `ffd` and `bfd` | 4 | 7/7 | 7/7 |
| `fdu` and `bdu` | 1 | 3/3 | 3/3 |
| `fgrep` and `bgrep` | 1 | 12/12 | 12/12 |
| `fjq` and `bjq` | 1 | 11/11 | 11/11 |
| `fawk` and `bawk` | 1 | 11/11 | 8/11 |
| **File queries** | | **44/44** | **41/44** |

Fire passed 132,941 applicable host comparisons. The host jq version limited eight additional checks. In the primary table, Blood missed `awk-csv-group`, `awk-count-key` and `awk-log-stats`. The fileless awk control passed for both.

### Both worker tables and supplements

| Cases | Workers | Fire matched host | Blood matched host |
| --- | ---: | ---: | ---: |
| Full single-worker file table | 1 | 44/44 | 34/44 |
| Parallel file search, disk usage and recursive grep | 4 | 10/12 | 10/12 |
| Recursive definition lookups | 4 | 4/4 | 4/4 |
| Everyday awk | 1 | 6/6 | 6/6 |

The primary table takes file search from the four-worker report and the four other tools from the single-worker report. The tables overlap. With one worker, Blood's seven file searches differed from the host. With four workers, both grep tools returned the same lines with the same multiplicities as the host on `grep-tree-list` and `grep-tree-lines`, in a different order. Both rows failed byte comparison. The four narrower definition lookups passed.

The required minimum and median idle percentages were 90% and 95%. They reached 91% and 97% before the session, then fell to 89% and 94%. The [results](evidence/macos-8063d481/results.json) include the full idle trace, output hashes and exclusions. All timings are omitted. The [trust report](evidence/macos-8063d481/disclosures.txt) lists foreign calls, symbols and linked libraries.

An [earlier release-image attempt](evidence/macos-8063d481/preflight-52364213877.json) stopped before benchmarking. One quiet window passed, but the live commit changed before the final freshness check. In the completed session, one stale build was discarded before the successful launch.

## M3 Ultra output checks on Fire 8063d481

**Fire matched all 44 primary file queries and Blood matched 41.** On December 28, we built all five Blood tools directly from [dev at b99c5650](https://github.com/anomalyco/blood/commit/b99c565020a853d51a370ef323c669c9f9753cc2) on macOS 27. We verified the live revision and all executable hashes at 19:51 UTC. The Fire executables were the ones that passed 132,941 host checks at `c530d18e`. The only changes since then were the measurement image selector and documentation.

| Primary comparison | Workers | Fire matched host | Blood matched host |
| --- | ---: | ---: | ---: |
| File search | 4 | 7/7 | 7/7 |
| Disk usage | 1 | 3/3 | 3/3 |
| Grep | 1 | 12/12 | 12/12 |
| JSON filters | 1 | 11/11 | 11/11 |
| Awk | 1 | 11/11 | 8/11 |

The three Blood misses were `awk-csv-group`, `awk-count-key` and `awk-log-stats`. Both passed the separate fileless awk control. We used the preflight in [bench_normalized.measure](../bench/dropin/bench_normalized.py) with zero warmups and zero timed rounds. Each comparison checked stdout and exit status. Only four-worker file lists from fd were sorted. These checks give no speed ranking.

### Additional checks on the same build

- At one worker, `ffd` matched all seven file searches byte for byte. `bfd` differed on all seven.
- At four workers, both disk usage tools matched all three queries. Both grep tools differed from the host on the two broad recursive searches. All four narrower definition lookups matched for both tools.
- Both awk tools matched the six everyday programs.

[Output hashes, build records and inputs](evidence/macos-8063d481/m3-ultra-parity.json) · [Fire trust manifests, symbols and linked libraries](evidence/macos-8063d481/m3-ultra-disclosures.txt)

## Fire c530d18e on macOS 26 and 27

**No benchmark launched on these hosts.** Fire passed 132,941 applicable host checks on the M3 Ultra and on each of three virtual M1s. The hosted jq version limited eight further comparisons. The [regular regression jobs](https://github.com/justrach/firelang/actions/runs/52337180353) passed.

The [first](evidence/macos-c530d18e/preflight-52337185039.json) and [second](evidence/macos-c530d18e/preflight-52346643513.json) hosted Macs each built the five Blood tools from source four times. The live branch changed during every build. The [third Mac](evidence/macos-c530d18e/preflight-52354899794.json) verified two of its four builds but missed all 20 quiet windows before the branch changed. On the [M3 Ultra](evidence/macos-c530d18e/preflight-m3-ultra.json), none of 36 windows passed. The highest idle sample was 87%.

### What changed

- [File search](https://github.com/justrach/firelang/commit/bd8ad541) can learn regex transitions from filename slices in the directory buffer. It reuses prior filtering decisions when it resumes and copies directory prefixes from the first complete output line.
- [Disk usage](https://github.com/justrach/firelang/commit/5eb3fc46) processes a new macOS metadata batch immediately. A checked theorem covers the entry count that permits skipping an extra read. An error after a successful batch preserves its subtotal.
- [Linux directory reads](https://github.com/justrach/firelang/commit/164ad1e1) use bounded batches for metadata. A new test checks 700 names against the inodes reported by the OS and detects skipped or repeated entries.
- The [complete comparison](https://github.com/justrach/firelang/commit/c530d18e) runs both worker tables and the grep and awk supplements on one verified Blood build. A busy closing window excludes timings from all four reports.

## Fire 293ac8bd and Blood dev at a32e09aa

**Fire matched all 44 file queries, including all seven four-worker searches. No timings qualified.** The [December 28 comparison](https://github.com/justrach/firelang/actions/runs/52317561824) used a virtual M1 with three logical CPUs. The runner built all five tools in each project from source. It verified [Blood dev at a32e09aa](https://github.com/anomalyco/blood/commit/a32e09aa2251ea4b6508dac260d5becd4f2c07ac) and all five Blood executables at 15:09 UTC immediately before launch.

| Tool | Workers | Fire matched host | Blood matched host |
|---|---:|---:|---:|
| `ffd` | 4 | 7/7 | 7/7 |
| `fdu` | 1 | 3/3 | 3/3 |
| `fgrep` | 1 | 12/12 | 12/12 |
| `fjq` | 1 | 11/11 | 11/11 |
| `fawk` | 1 | 11/11 | 8/11 |

Blood differed from the host on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. Both tools also passed the separate fileless awk control. The five Fire reference suites passed 132,930 applicable checks. The host jq limited eight additional comparisons.

The minimum and median CPU idle readings were 90% and 97% before the session and 86% and 93.5% afterward. Both closing readings missed the required 90% minimum and 95% median. The [results](evidence/macos-293ac8bd/results.json) retain output hashes and exit codes and omit the timings. The [trust disclosures](evidence/macos-293ac8bd/disclosures.txt) list Fire's external calls and linked libraries.

### Changes in this build

In [parallel file search](https://github.com/justrach/firelang/commit/293ac8bd), the last local child can take over its parent's descriptor slot after opening successfully. A worker closes finished directory records from the top down and trims the stack once. The new tests exercise sibling chains with inherited ignore rules at one, four and eight workers. The [runtime cleanup](https://github.com/justrach/firelang/commit/5790a4ce) also shares error handling and returns zero if the wall clock cannot be read.

Three earlier preflights launched no benchmark. The [first hosted Mac](evidence/macos-293ac8bd/preflight-52292691663.json) missed every quiet window. Blood moved during each of the [second host's four builds or waits](evidence/macos-293ac8bd/preflight-52307026626.json). The [local M3 Ultra](evidence/macos-293ac8bd/preflight-m3-ultra.json) verified the same Blood commit as the measured session but missed all 40 idle windows.

At 15:45 UTC we rebuilt all five Blood tools on the M3 Ultra and verified [dev at 45e3ef80](https://github.com/anomalyco/blood/commit/45e3ef80b4d8e082e819e4ff818c0b6b2e73afa9). The [five local executables](evidence/macos-293ac8bd/followup-m3-ultra.json) were byte-identical to their local builds at `a32e09aa`. The hosted results above belong to the M1 build at `a32e09aa`.

## Four-worker recursive grep on Fire 1443d801

Both tools matched the host on all four [definition lookups](../bench/dropin/README.md#optional-recursive-source-lookups) for [#149](https://github.com/justrach/firelang/issues/149). The [December 28 run](https://github.com/justrach/firelang/actions/runs/52288751642) checked the exact bytes and exit codes for file lists and numbered lines in LLVM and Clang. The virtual M1 exposed three logical CPUs to the four workers. The workflow built all five Blood tools from source and verified [dev at d91143d1](https://github.com/anomalyco/blood/commit/d91143d1b46f5bd051f8ba1c853bb53d37cf5cad) at 12:27 UTC just before launching the searches.

The minimum and median CPU idle readings were 90% and 96% before the session, then 87% and 96.5% afterward. The last window missed the 90% minimum, so no timing qualified. The [broader recursive searches](#virtual-m1-on-macos-26) still have a separate output-order limitation.

[Builds, output hashes and idle samples](evidence/macos-1443d801/results.json) · [Fire trust manifests, symbols and linked libraries](evidence/macos-1443d801/disclosures.txt)

## Fire 41eb5e6c and Blood dev at 3edf82ef

**All seven four-worker file searches matched the reference. The host was too busy to establish a speed winner.** The [December 28 run](https://github.com/justrach/firelang/actions/runs/52276749462) built the five Fire tools with the seed-built compiler and compiled all five Blood tools directly from [Blood dev at 3edf82ef](https://github.com/anomalyco/blood/commit/3edf82efc987e08360af83c4bbec786f4f72ce50) using Blood 0.0.25. The runner verified the live commit and all five executable hashes immediately before timing at 11:02 UTC.

On the virtual M1, Fire passed 132,921 applicable host comparisons. The installed jq limited eight additional checks. In the public file workloads, Fire matched **44 of 44** and Blood matched **41 of 44**. Both passed the separate fileless awk control.

| Tool | Workers | Fire matched host | Blood matched host |
|---|---:|---:|---:|
| `ffd` | 4 | 7/7 | 7/7 |
| `fawk` | 1 | 11/11 | 8/11 |
| `fdu` | 1 | 3/3 | 3/3 |
| `fgrep` | 1 | 12/12 | 12/12 |
| `fjq` | 1 | 11/11 | 11/11 |

The run failed on three Blood output comparisons (`awk-csv-group`, `awk-count-key` and `awk-log-stats`). CPU idle fell from 92% minimum and 98.5% median before measurement to 82% minimum and 90% median afterward. We excluded all timings from this session. An [earlier attempt](https://github.com/justrach/firelang/actions/runs/52268378076) stopped before measurement when Blood dev advanced during four successive builds.

[Source, binary and output hashes plus idle samples](evidence/macos-41eb5e6c/results.json) · [Trust manifests, symbols and linked libraries](evidence/macos-41eb5e6c/disclosures.txt)

## Post-merge coverage

The [post-merge measurements requested in #171](https://github.com/justrach/firelang/issues/171) use sessions that passed both idle checks on virtual M1 hosts. The runs used different source revisions, so their results stay separate.

| Workload | Fire revision | Where to find the results |
|---|---|---|
| Five utilities, one worker | `180f2ecc` | [44 file queries and exclusions](#single-worker-results-on-the-merged-compiler) |
| Parallel tools, four workers | `abc27082` | [File search, disk usage and recursive grep](#virtual-m1-on-macos-26) |
| 20 hbench kernels and 1BRC | `abc27082` | [240 kernel calls and six runs on 3,746,704 NOAA observations](#virtual-m1-on-macos-26) |

The [programming experiments](measurements-0.0.3.13.md#programming-experiments) report first-attempt results separately. Fire passed 32 of 48 cases in round 3. An experimental compiler passed 42 of 48 in round 4.

## Single-worker results on the merged compiler

**Fire won 29 of 34 comparable file queries with one worker.** On December 28, the [hosted Mac run](https://github.com/justrach/firelang/actions/runs/52253961590) built [Fire 180f2ecc](https://github.com/justrach/firelang/commit/180f2ecc5a56b2ba54a56c7c56d4fa56b442d56d) from its seed and [Blood 889a66e2](https://github.com/anomalyco/blood/commit/889a66e2328fad7e34522456217e9d1ddb73f9c4) from the comparison workflow's pinned revision. The machine was a virtual Apple M1 with three logical CPUs on macOS 26.7.3. The five Fire tools passed 132,909 host checks. The runner skipped eight additional comparisons because of limitations in the installed jq.

The [held-out suite](../bench/dropin/bench_normalized.py) ran two warmups and six timed processes per implementation. Each ratio divides median Blood time by median Fire time for one query. The last column gives the geometric mean across eligible queries. Values above 1 favor Fire. The idle samples had a minimum of 90% and median of 96.5% before the suite and a minimum of 90% and median of 95% afterward.

| One worker | Fire matched host | Blood matched host | Fire wins on matched queries | Blood / Fire |
|---|---:|---:|---:|---:|
| `fawk` | 11/11 | 8/11 | 8/8 | 1.584× |
| `fdu` | 3/3 | 3/3 | 3/3 | 1.049× |
| `ffd` | 7/7 | 0/7 | — | — |
| `fgrep` | 12/12 | 12/12 | 7/12 | 1.100× |
| `fjq` | 11/11 | 11/11 | 11/11 | 2.138× |

The job reported a failure. Blood's output differed on three awk queries and all seven one-worker file searches. We excluded those ten cases and the fileless awk control. The one-worker suite gives no speed comparison for `ffd`.

### Other sessions on this host

- At four workers, both tools matched the reference on all seven file searches and all three disk-usage queries. Both broad recursive grep cases differed from the reference in line order. The closing idle window fell to 59% minimum and 94% median. No four-worker timings qualified. The separate definition lookups never launched.
- The six everyday awk programs agreed with the reference. All 240 hbench calls matched the expected C results, and all six weather runs matched the integer reference. Each session missed its closing idle threshold. The [earlier quiet run](#virtual-m1-on-macos-26) reports the four-worker, hbench and weather timings at its own Fire and Blood revisions.

[Inputs, activity, eligibility and samples](evidence/macos-180f2ecc/results.json) · [Fire trust manifests, symbols and linked libraries](evidence/macos-180f2ecc/disclosures.txt). The report keeps the original output hashes and exit codes. It omits timing fields for rejected sessions, mismatches and the fileless control.

## Fire d59cf64f and Blood dev at abc646a5

**Fire led four of the five averages on comparable cases.** Four-worker `ffd` took 0.71% less time overall than `bfd`. It took 3.30% less time on the first pass and 1.94% more in reverse order. Single-worker `fdu` took 0.73% more time than `bdu`. Omitting one round could change the winner for disk usage.

This was a diagnostic on a busy M3 Ultra. Median CPU idle was 63.5% before timing and 63% after. A release measurement requires a minimum of 90% and a median of 95% in both windows.

[Fire d59cf64f](https://github.com/justrach/firelang/commit/d59cf64fee341edd637531f79cbe7eb61c074e33) reuses inherited ignore rules, avoids copying paths for relative ignore-file lookups and defers storing a directory frame when `fdu` only needs a subtotal. The five checked tools rebuilt byte for byte with the seed-built compiler. The table covers those CPU binaries, before the subsequent resource fork and partial-read fixes.

We built the five Blood tools from source and verified [dev at abc646a5](https://github.com/anomalyco/blood/commit/abc646a5586e17b351ea8ee61893ea0fba33ce21) at launch on December 27, 2026 at 11:33 UTC. By the end, the branch had reached [b740cd40](https://github.com/anomalyco/blood/commit/b740cd40715ab9dc243ee09f9498b0a2e1408b6a).

Fire matched the host reference on all 136 file cases. Blood matched 128. The eight exclusions were three `bawk` cases on each input set and two `bdu` cases on the replica. The two fileless controls are separate. Timing requires matching output and exit status. Only unordered parallel paths are sorted.

Each comparison rotates fresh processes through two warmups and six measured rounds. Ratios above 1 favor Fire. Each ratio is the geometric mean across cases of the median Blood time divided by the median Fire time. The last column shows the range when omitting each round in turn. The order rows break down the same 56 searches.

| Tools | Workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 56/56 | 29/56 | 1.0072× | 1.0017–1.0083× |
| ffd forward | 4 | 28/28 | 16/28 | 1.0341× | 1.0224–1.0402× |
| ffd reverse | 4 | 28/28 | 13/28 | 0.9810× | 0.9684–0.9876× |
| fdu / bdu | 1 | 10/12 | 5/10 | 0.9927× | 0.9790–1.0094× |
| fgrep / bgrep | 1 | 24/24 | 19/24 | 1.1402× | 1.1380–1.1423× |
| fjq / bjq | 1 | 22/22 | 20/22 | 1.8636× | 1.7806–1.9061× |
| fawk / bawk | 1 | 16/22 | 10/16 | 1.1936× | 1.1843–1.2019× |

[Samples](evidence/blood-dev-abc646a5/samples.tsv) · [Scores and exclusions](evidence/blood-dev-abc646a5/summary.json) · [Builds](evidence/blood-dev-abc646a5/builds.json) · [Inputs](evidence/blood-dev-abc646a5/inputs.json) · [Idle checks](evidence/blood-dev-abc646a5/activity.tsv) · [Proofs and symbols](evidence/blood-dev-abc646a5/symbols.txt) · [Checksums](evidence/blood-dev-abc646a5/SHA256SUMS)

The [hosted Mac](https://github.com/justrach/firelang/actions/runs/52102159863) passed the Fire reference tests. Blood dev moved during each of the three builds, so timing never started. [Hosted build records](evidence/blood-dev-abc646a5/hosted/summary.json) · [Proofs and symbols](evidence/blood-dev-abc646a5/hosted/symbols.txt)

## Fire 68e5cd52 and Blood dev at ff339b8e

**Four-worker file search was too close to call.** On the M3 Ultra, `ffd` took 0.28% less time than `bfd` overall. It took 1.84% more time in the first pass and 2.36% less time with the tree order reversed. Omitting one timing round could also reverse the lead. The other four Fire tools stayed ahead in every such calculation.

This was a **busy Mac diagnostic**. Median CPU idle was 61% before the run and 3.5% afterward. A release measurement needs at least 95% median and 90% minimum in both windows.

### What changed in file search

[Blood’s matcher](https://github.com/anomalyco/blood/blob/ff339b8e178ddfeeb4eb6c7eb326864352110203/apps/bfd/pattern.blood#L340-L416) checks how much of a full-path pattern a directory already satisfies. [Fire’s implementation](https://github.com/justrach/firelang/commit/68e5cd52) runs the regular expression through the directory’s final slash once and reuses that state for each filename. A missing transition sends the search back to the full text. The search also keeps the existing handling for multiple patterns and Unicode boundaries.

Eight new tests compare full paths against `fd`, including negated ignore rules for hidden files. All 5,983 host checks and 720 randomized walks passed. The seven standard queries use basenames, so this table cannot attribute a speed change to prefix reuse. We also tried limiting simultaneous directory reads. That slowed both development trees, so all four workers remain free to open and read directories together.

### M3 Ultra results at ff339b8e

All five Fire tools rebuilt byte for byte with the seed-built compiler. Stage 2 and stage 3 compiler objects matched. The five suites passed 132,810 checks in total and the audit passed 114 checks. Checked Fire code relies on foreign runtime calls listed in the evidence.

We compiled the five Blood tools from source and verified [the live dev revision](https://github.com/anomalyco/blood/commit/ff339b8e178ddfeeb4eb6c7eb326864352110203) immediately before launch at 03:22 UTC on December 27, 2026. At the end, the branch had reached [99dfdd42](https://github.com/anomalyco/blood/commit/99dfdd42a882639b320b6701467838599d4f6e4b). We rebuilt and verified that revision separately. Only `bjq` had the same executable hash. The table describes the launch revision.

Fire matched all 136 file cases. Blood matched 128. On both input sets, `bawk` differed on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. On the replica, `bdu` differed on `du-directories` and `du-depth`. Those eight comparisons have no timings. The two fileless awk controls are separate. Only unordered parallel file listings allow sorting.

Each case used two warmups and six timed processes per tool in rotating order. The ratio is the geometric mean of the median Blood time divided by the median Fire time. Above one favors Fire. The last column omits each round in turn. The two order rows break down the same 56 searches.

| Tools | Workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 56/56 | 25/56 | 1.0029× | 0.9790–1.0166× |
| ffd forward | 4 | 28/28 | 9/28 | 0.9820× | 0.9682–0.9913× |
| ffd reverse | 4 | 28/28 | 16/28 | 1.0242× | 0.9830–1.0479× |
| fdu / bdu | 1 | 10/12 | 9/10 | 1.0755× | 1.0474–1.0930× |
| fgrep / bgrep | 1 | 24/24 | 21/24 | 1.1494× | 1.1465–1.1589× |
| fjq / bjq | 1 | 22/22 | 20/22 | 1.7122× | 1.6873–1.7339× |
| fawk / bawk | 1 | 16/22 | 11/16 | 1.2506× | 1.2220–1.2756× |

[Samples](evidence/blood-dev-ff339b8e/samples.tsv) · [Scores and exclusions](evidence/blood-dev-ff339b8e/summary.json) · [Builds](evidence/blood-dev-ff339b8e/builds.json) · [Later build](evidence/blood-dev-ff339b8e/follow-up.json) · [CPU activity](evidence/blood-dev-ff339b8e/activity.tsv) · [Inputs](evidence/blood-dev-ff339b8e/inputs.json) · [Proof and linked symbols](evidence/blood-dev-ff339b8e/symbols.txt) · [Checksums](evidence/blood-dev-ff339b8e/SHA256SUMS)

### Hosted checks for Fire 68e5cd52

The [first hosted Mac](https://github.com/justrach/firelang/actions/runs/52049719952) recorded no timings. A [new check](https://github.com/justrach/firelang/commit/abed3d82) caught two stale builds immediately after compilation. Blood moved from `8825ee0f` to `563100c1` during the first build and to `72509333` during the second. The third matched the live revision, but none of 40 CPU idle windows passed. [Build records and CPU samples](evidence/blood-dev-ff339b8e/hosted-initial/summary.json) · [Proof and linked symbols](evidence/blood-dev-ff339b8e/hosted-initial/symbols.txt)

The [second Mac](https://github.com/justrach/firelang/actions/runs/52055494303) reached a 90% minimum and 95% median idle level. By then Blood had moved from `bed352ab` to `7b44a599`. The next two builds, `376ab923` and `43b6d55e`, were stale when compilation finished. The launch check prevented any timing of a stale build. [Build records and CPU samples](evidence/blood-dev-ff339b8e/hosted/summary.json) · [Proof and linked symbols](evidence/blood-dev-ff339b8e/hosted/symbols.txt)

Both hosted Macs passed the five Fire reference suites. The [regression tests](https://github.com/justrach/firelang/actions/runs/52049721037) passed on macOS, Linux and Windows. The quiet five-tool comparison against current Blood dev remains open.

At 05:06 UTC we checked [another build](evidence/blood-dev-ff339b8e/follow-up.json) against [Blood dev at 40b335ff](https://github.com/anomalyco/blood/commit/40b335fff774e1c40185a25e6a8cdb05bfe32bdc). All five executable hashes differed from the timed build, even though the sources in `apps/bfd` and `pkg/walk` were unchanged. We recorded no timings for this build.

## Fire 4322d3c3 and Blood dev at b062f7f6

**Busy Mac diagnostic.** Fire led in four of the five comparisons. At four workers, `ffd` took 1.7% longer than `bfd`. Median CPU idle time was 2% before timing and 26.5% afterward. The release threshold is 95% in both windows, with every sample at least 90%.

The seed-built compiler reproduced all five [Fire executables](https://github.com/justrach/firelang/commit/4322d3c3db79717ba09efa91afc4917f7cc60970) byte for byte. We built all five [Blood tools](https://github.com/anomalyco/blood/commit/b062f7f64d466be2595c005b2fc983bea82c476f) from source with their pinned seed and verified the live `dev` tip at launch on December 27, 2026 at 01:04 UTC. The branch had reached `d9cafe10` by the end of the session. A [later source build](evidence/blood-dev-b062f7f6/follow-up.json) at `5a95c7d8` changed all five executable hashes. We recorded no timings for that build.

### What changed

- Like [Blood’s walker](https://github.com/anomalyco/blood/blob/b062f7f64d466be2595c005b2fc983bea82c476f/apps/bfd/par_walk.blood#L1339-L1424), [`ffd`](https://github.com/justrach/firelang/commit/fa4eafeb) opens the final directory component without an extra slash. On macOS, a worker taking over a 1,023-byte path could miss every match under it. POSIX searches now enter `--base-directory` once before starting workers, so its length does not count against each relative path.
- The [Linux fix](https://github.com/justrach/firelang/commit/4322d3c3) checks whether the current directory still has a link when musl cannot return its full path. The new tests cover both named roots and `.` at the path limit. In total, `ffd` passed 5,975 host checks on macOS and 6,132 under musl on Linux ARM64.
- [Hosted builds](https://github.com/justrach/firelang/commit/f4f47df7) now compile two Blood tools at once in separate workspaces. At `ffa154ff`, all five executable hashes matched a serial build. In the [hosted run](https://github.com/justrach/firelang/actions/runs/52032695063) at Fire `f4f47df7`, Blood moved before launch on all three attempts. That Mac recorded no timings.

### Results at b062f7f6

Fire matched all 136 file cases. Blood matched 128. On both the original and replica inputs, `bawk` differed on `awk-csv-group`, `awk-count-key` and `awk-log-stats`. On the replica, `bdu` differed on `du-directories` and `du-depth`. We excluded those eight comparisons from both sides and recorded the two fileless awk controls separately. Both search tools matched all seven queries on four trees in forward and reverse order. Only parallel file listings allow sorting.

Each case used two warmups and six timed processes per tool in rotating order. The ratio is the geometric mean of median Blood time divided by median Fire time. Above one favors Fire. The last column gives the range after omitting each timing round in turn.

| Tools | Workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 56/56 | 22/56 | 0.9828× | 0.9754–0.9945× |
| fdu / bdu | 1 | 10/12 | 8/10 | 1.0302× | 1.0005–1.0784× |
| fgrep / bgrep | 1 | 24/24 | 21/24 | 1.1571× | 1.1528–1.1629× |
| fjq / bjq | 1 | 22/22 | 20/22 | 1.8249× | 1.8168–1.8365× |
| fawk / bawk | 1 | 16/22 | 10/16 | 1.2098× | 1.2004–1.2174× |

[Samples](evidence/blood-dev-b062f7f6/samples.tsv) · [Scores and exclusions](evidence/blood-dev-b062f7f6/summary.json) · [Builds](evidence/blood-dev-b062f7f6/builds.json) · [CPU activity](evidence/blood-dev-b062f7f6/activity.tsv) · [Inputs](evidence/blood-dev-b062f7f6/inputs.json) · [Proof and linked symbols](evidence/blood-dev-b062f7f6/symbols.txt) · [Checksums](evidence/blood-dev-b062f7f6/SHA256SUMS)

## Fire 7601ff2c and Blood dev at 464feb4c

**Four tools led on comparable cases. Four-worker file search took 1.4% longer than Blood.** The M3 Ultra missed both idle windows, so this diagnostic run cannot qualify a release.

We rebuilt all five [Fire tools](https://github.com/justrach/firelang/commit/7601ff2cac783242c6d716f82d6397f99e17a950) byte for byte from the seed-built compiler. We built all five [Blood tools](https://github.com/anomalyco/blood/commit/464feb4ccb34a53b3353eb465fb23b36795a60d9) from source and checked the live `dev` tip just before launch on December 26, 2026 at 21:33 UTC. Blood advanced to [f3d6d511](https://github.com/anomalyco/blood/commit/f3d6d5113b270b51d1b0cb17090821fa078e739d) by the time the comparison ended. The results describe the build at launch.

### What changed in ffd

- Following [Blood’s directory walker](https://github.com/anomalyco/blood/blob/464feb4ccb34a53b3353eb465fb23b36795a60d9/pkg/walk/raw_walk.blood#L611-L644), Fire opens nested ignore files through the directory the worker already has open. It keeps path lookups for ancestors, linked Git excludes, `--base-directory`, Windows and paths near the length limit.
- [The new walker](https://github.com/justrach/firelang/commit/4ef7b3b7) avoids a second metadata lookup at ordinary roots. It still checks devices with `--one-file-system`. An empty-directory search no longer reopens a directory after successfully reading it to the end and finding no children.
- Limiting concurrent opens failed to help consistently on development trees. All four workers remain free to open directories. We kept the public directory APIs on macOS.

The revised tool passed 5,961 comparisons with `fd` and 720 randomized checks across one, four and eight workers. All 114 audit checks passed. The Fire proofs cover checked code. Native OS and allocator calls remain foreign assumptions.

### Primary results at 464feb4c

Fire matched all 136 reference outputs and exit codes. Blood matched 128. Six awk and two du mismatches excluded those rows from both sides’ timings. The two fileless awk controls are separate. Only unordered parallel file listings allow sorting.

For each held-out case, the [benchmark](../bench/dropin/bench_normalized.py) rotated process order across two warmups and six timed rounds. Each ratio is the geometric mean of median Blood time divided by median Fire time. Above 1 favors Fire. The last column shows the range after leaving out each round in turn. The 56 file searches comprise seven queries on four trees in each of two orders. The forward and reverse rows show the same results by order.

| Tools | Workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 56/56 | 23/56 | 0.9860× | 0.9725–0.9924× |
| ffd forward | 4 | 28/28 | 11/28 | 0.9704× | 0.9494–0.9903× |
| ffd reverse | 4 | 28/28 | 12/28 | 1.0018× | 0.9681–1.0373× |
| fdu / bdu | 1 | 10/12 | 8/10 | 1.0175× | 1.0069–1.0341× |
| fgrep / bgrep | 1 | 24/24 | 23/24 | 1.1619× | 1.1589–1.1654× |
| fjq / bjq | 1 | 22/22 | 20/22 | 1.7813× | 1.7726–1.7959× |
| fawk / bawk | 1 | 16/22 | 10/16 | 1.1966× | 1.1907–1.2031× |

[Samples](evidence/blood-dev-464feb4c/samples.tsv) · [Scores and exclusions](evidence/blood-dev-464feb4c/summary.json) · [Builds](evidence/blood-dev-464feb4c/builds.json) · [CPU activity](evidence/blood-dev-464feb4c/activity.tsv) · [Inputs](evidence/blood-dev-464feb4c/inputs.json) · [Proof and linked symbols](evidence/blood-dev-464feb4c/symbols.txt) · [Checksums](evidence/blood-dev-464feb4c/SHA256SUMS)

A [separate hosted attempt](https://github.com/justrach/firelang/actions/runs/52010896147) stopped before timing. The runner built Blood at `43601ca5`, then saw `e53b5cd2` at launch. The [manual comparison](../bench/dropin/README.md#recording-cpu-activity-on-macos) now keeps the receipts for such attempts and allows up to two fresh builds before the first measurement.

## Fire e8213372 and Blood dev at f09c97e2

**Busy Mac diagnostic. This run does not qualify for release.** With four workers each, `ffd` took 4.2% longer than `bfd` across 56 file searches. Fire won 18 of those searches. Blood stayed ahead when we omitted each timing round in turn. Fire led on comparable cases for `fdu`, `fgrep`, `fjq` and `fawk`.

We rebuilt [Fire e8213372](https://github.com/justrach/firelang/commit/e82133720f432aba1ea6c6b9aacaf3f82d51ec6d) and reproduced all five native tool binaries byte for byte. We built all five Blood tools from [dev at f09c97e2](https://github.com/anomalyco/blood/commit/f09c97e2fff0fcd2a1f247bb21fff1be05556c06) using the upstream seed. We verified that commit against the live branch immediately before timing on December 26, 2026 at 19:19 UTC. The branch had advanced to `c6419465` when timing ended. [Rebuilding that revision](evidence/blood-dev-f09c97e2/follow-up.json) changed all five executable hashes. The timings apply only to `f09c97e2`.

CPU idle time had a minimum of 23% and a median of 57.5% before timing. Afterward the minimum was 30% and the median was 35%. Release measurements require at least 90% minimum and 95% median in both windows. The two release preflights failed before timing began. The separate diagnostic includes all measured rounds. Verification and Git activity overlapped the diagnostic’s opening idle samples.

### What changed in file search

Blood’s [regex engine](https://github.com/anomalyco/blood/blob/f09c97e2fff0fcd2a1f247bb21fff1be05556c06/pkg/regex/README.md#L63) prepares lookup tables in advance. [Fire now prepares the first lookup](https://github.com/justrach/firelang/commit/b4f1c79e) before sharing the search with workers. For a case-insensitive search for `abc`, 254 first bytes can restart the search immediately. Only `a` and `A` can start a match. If one alternative fails, the others still get a chance.

Blood’s [parallel file search](https://github.com/anomalyco/blood/blob/f09c97e2fff0fcd2a1f247bb21fff1be05556c06/apps/bfd/par_walk.blood) and [scheduler](https://github.com/anomalyco/blood/blob/f09c97e2fff0fcd2a1f247bb21fff1be05556c06/pkg/walk/par_walk.blood) were unchanged since the previous local comparison. Its [filename matcher](https://github.com/anomalyco/blood/blob/f09c97e2fff0fcd2a1f247bb21fff1be05556c06/apps/bfd/pattern.blood#L1006-L1034) can check whether a filename matches without finding the position of the match. Recent [Unicode boundary changes](https://github.com/anomalyco/blood/commit/e253517c) affect specific regexes. These timings cannot isolate the effect of any one change.

The five macOS suites passed 132,754 applicable checks, including 20 new `fd` comparisons. Eight jq comparisons were skipped due to host limitations. The audit passed 114 checks including 77 Lean files. The [freshness check](../bench/dropin/README.md#build-blood-from-source-on-apple-silicon-or-linux-x64) also rejected an earlier build at `1da1b07c`. We never timed that build.

### Primary results at f09c97e2

Fire matched all 136 reference outputs and exit codes. Blood matched 128. Two `bdu` and six `bawk` results differed from the reference. We excluded those cases from everyone’s timings. Two fileless awk controls are listed separately. Only unordered parallel file listings were sorted.

The [normalized benchmark](../bench/dropin/bench_normalized.py) used two warmups and six fresh timed processes per tool and case, rotating the order. Each ratio is the geometric mean of per-case median Blood time divided by median Fire time. Above 1 favors Fire. The last column shows the range after dropping each round in turn. Forward and reverse split the same 56 searches by tree order.

| Tools | Workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 56/56 | 18/56 | 0.9599× | 0.9400–0.9794× |
| ffd forward | 4 | 28/28 | 9/28 | 0.9535× | 0.9238–0.9771× |
| ffd reverse | 4 | 28/28 | 9/28 | 0.9662× | 0.9547–0.9876× |
| fdu / bdu | 1 | 10/12 | 7/10 | 1.0213× | 1.0134–1.0309× |
| fgrep / bgrep | 1 | 24/24 | 20/24 | 1.1551× | 1.1463–1.1627× |
| fjq / bjq | 1 | 22/22 | 20/22 | 1.8074× | 1.7958–1.8205× |
| fawk / bawk | 1 | 16/22 | 10/16 | 1.1807× | 1.1635–1.2005× |

[Samples](evidence/blood-dev-f09c97e2/samples.tsv) · [Scores and exclusions](evidence/blood-dev-f09c97e2/summary.json) · [Builds](evidence/blood-dev-f09c97e2/builds.json) · [CPU activity](evidence/blood-dev-f09c97e2/activity.tsv) · [Inputs](evidence/blood-dev-f09c97e2/inputs.json) · [Proof and linked symbols](evidence/blood-dev-f09c97e2/symbols.txt) · [Checksums](evidence/blood-dev-f09c97e2/SHA256SUMS)

### Hosted Mac with Blood dev at 632b1b66

**At four workers, `ffd` won all seven searches and took 6.9% less time overall.** Both programs matched `fd` every time. Removing any one of the six measured rounds left Fire ahead. The smaller [hosted comparison](https://github.com/justrach/firelang/actions/runs/51995676757) used one source tree on a virtual M1 with three CPUs and macOS 26.7.3. Its seven file searches stand apart from the 56 on the M3 Ultra.

The runner rebuilt [Fire e8213372](https://github.com/justrach/firelang/commit/e82133720f432aba1ea6c6b9aacaf3f82d51ec6d) and the five Blood tools from [dev at 632b1b66](https://github.com/anomalyco/blood/commit/632b1b6655b4f23bfeaa0e809eb2fce5ee592ab8). The Fire suites passed 132,700 applicable checks. The four-worker session passed both idle checks. Minimum and median idle were 90% and 95.5% before timing, then 91% and 97% afterward.

| Four workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|
| ffd / bfd | 7/7 | 7/7 | 1.0736× | 1.0228–1.0920× |
| fdu / bdu | 3/3 | 3/3 | 1.0270× | 1.0039–1.0587× |
| fgrep / bgrep | 0/2 | — | — | — |

**The full workflow failed.** Both recursive grep cases differed from ripgrep at four workers. All three programs agreed at one worker. Fire repeated those bytes at four workers, while ripgrep and Blood each produced different output hashes on repeat. The cause is unconfirmed. Both comparisons keep their failed checks and have no timings.

At one worker, Fire matched all 45 reference results including one fileless awk control. Three Blood awk cases and all seven Blood file searches failed the byte comparison. The file searches returned the same exit codes and byte counts as `fd`. The session’s closing CPU idle minimum was 12% and its median was 16%. We cannot combine those timings with the four-worker results to claim a five-tool win.

The separate everyday awk session passed both idle checks and Fire led on all six cases. The four searches for source definitions split two apiece and missed the closing idle check. All 20 compiler kernels matched C and all six weather runs matched the reference. Both of those sessions also missed the closing idle check.

[Four workers](evidence/blood-dev-632b1b66/held-4.json) · [One worker](evidence/blood-dev-632b1b66/held-1.json) · [Everyday awk](evidence/blood-dev-632b1b66/everyday-awk.json) · [Source definitions](evidence/blood-dev-632b1b66/grep-definitions.json) · [Builds, scores and idle logs](evidence/blood-dev-632b1b66/summary.json) · [Proof and linked symbols](evidence/blood-dev-632b1b66/symbols.txt) · [Checksums](evidence/blood-dev-632b1b66/SHA256SUMS)

## Fire 56e0a802 and Blood dev at 6410e5ec

**Busy Mac diagnostic. This run does not qualify for release.** CPU idle time had a minimum of 0% and a median of 36% before timing. Afterward the minimum was 46% and the median was 57.5%. Both windows missed the 90% minimum and 95% median requirements. The load makes small differences hard to interpret.

We rebuilt [Fire 56e0a802](https://github.com/justrach/firelang/commit/56e0a802fcebec5cb4015c3aa2182f1703995dcf) from the seed and reproduced all five release binaries byte for byte. We built all five Blood tools from [6410e5ec](https://github.com/anomalyco/blood/commit/6410e5eca62f27277903b08a8b7cc32903106a10). That commit matched the live `dev` branch at launch on December 26, 2026 at 17:12 UTC. The branch had advanced to `237b1c30` when timing ended.

### What changed

- File search can [decide some patterns from the first byte](https://github.com/justrach/firelang/commit/70d125e8), [close a parent directory after the last sibling opens](https://github.com/justrach/firelang/commit/c0c88a72) and [honor Git’s exclude-file selection](https://github.com/justrach/firelang/commit/6f14f30a).
- The compiler can send all 256 proof groups and a wake-up in 257 bytes. A [16-worker build](https://github.com/justrach/firelang/commit/e588e822) exercises the last group and compares the whole object with a serial build.
- The [reference tests](https://github.com/justrach/firelang/commit/56e0a802) can drain a child's output while supplying stdin. All five suites completed on macOS with 132,734 checks. The audit passed 116 checks including 77 Lean files.
- Development trials of earlier work sharing, shorter directory record copies and speculative searches in `fgrep` produced mixed results. The measured build excludes those experiments.

### Primary results at 6410e5ec

At four workers, `ffd` took 3.6% longer than `bfd` across 56 searches. Both programs matched `fd` in every case. Across the five tools Fire matched 136 of 136 reference results. Blood matched 128. Six awk and two disk usage mismatches are excluded for every participant.

The [normalized benchmark](../bench/dropin/bench_normalized.py) ran two warmups and six timed processes per case in rotating order. Only parallel file listings were sorted. The ratio is the geometric mean of Blood median time divided by Fire median time for each comparable case. Above 1 favors Fire. The last column drops each round in turn. The forward and reverse rows split the same 56 searches by tree order.

| Tools | Workers each | Comparable | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 56/56 | 22/56 | 0.9650× | 0.9582–0.9731× |
| ffd forward | 4 | 28/28 | 11/28 | 0.9917× | 0.9799–0.9993× |
| ffd reverse | 4 | 28/28 | 11/28 | 0.9391× | 0.9187–0.9582× |
| fdu / bdu | 1 | 10/12 | 8/10 | 1.0439× | 1.0303–1.0595× |
| fgrep / bgrep | 1 | 24/24 | 20/24 | 1.1482× | 1.1399–1.1555× |
| fjq / bjq | 1 | 22/22 | 21/22 | 1.8092× | 1.7337–1.9006× |
| fawk / bawk | 1 | 16/22 | 11/16 | 1.2352× | 1.2274–1.2474× |

[Samples](evidence/blood-dev-6410e5ec/samples.tsv) · [Scores and exclusions](evidence/blood-dev-6410e5ec/summary.json) · [Builds](evidence/blood-dev-6410e5ec/builds.json) · [CPU activity](evidence/blood-dev-6410e5ec/activity.tsv) · [Inputs](evidence/blood-dev-6410e5ec/inputs.json) · [Proof and linked symbols](evidence/blood-dev-6410e5ec/symbols.txt) · [Checksums](evidence/blood-dev-6410e5ec/SHA256SUMS)

### How the file searches differ

Blood’s [parallel search](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/apps/bfd/par_walk.blood) and [shared scheduler](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/pkg/walk/par_walk.blood) were byte-identical at [Blood compiler tag `v0.0.23`](https://github.com/anomalyco/blood/tree/v0.0.23) and the measured `dev` commit. Other code changed. The timings do not isolate how much each technique contributes to the gap.

| Technique | How Blood uses it | What Fire does |
|---|---|---|
| Relative directory opens | [Queue siblings before opening the next child](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/pkg/walk/par_walk.blood#L364-L430) and keep a bounded number of parent handles. | [Workers](https://github.com/justrach/firelang/blob/56e0a802fcebec5cb4015c3aa2182f1703995dcf/examples/tools/pure/ffd.fire#L5115-L5220) keep a parent open until the last local sibling opens. A worker taking over a directory uses the full path. |
| Work sharing | Start with a [short breadth-first walk](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/apps/bfd/par_walk.blood#L1819-L1878) and distribute shallow jobs early. | Fire divides pending work at startup. Busy workers then offer half their queued directories to idle peers. Earlier sharing and brief pauses before overlapping opens both gave mixed development results. |
| Directory reads | [Stream entries](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/apps/bfd/par_walk.blood#L964-L1028) when ignore rules are disabled. On macOS its [raw cursor](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/std/os/fd.blood#L43) calls `__getdirentries64` directly. | Fire uses the [public directory functions](https://github.com/justrach/firelang/blob/56e0a802fcebec5cb4015c3aa2182f1703995dcf/runtime/os.c#L403-L426) and reuses the names buffer. The [runtime rules](../AGENTS.md) exclude direct calls to the private Darwin interface. |

### Follow-up to the measured build

Blood [builds regex transition tables in advance](https://github.com/anomalyco/blood/blob/6410e5eca62f27277903b08a8b7cc32903106a10/pkg/regex/README.md#L63). Fire now [prepares the first lookup](../examples/tools/pure/ffd.fire) before distributing work. For example, a case-insensitive search for `abc` can restart immediately on 254 possible first bytes. Only `a` and `A` could begin a match. When a pattern offers several alternatives, a failed first choice still leaves the others available.

The change passed 20 additional one- and four-worker comparisons with `fd` and 720 randomized walks. Back-to-back development checks favored the new version on both trees overall. Individual cases split evenly, and separate runs on the larger tree gave mixed results. The timings for `56e0a802` predate this change. A [four-byte loop](https://github.com/anomalyco/blood/commit/2348e64e) we also tried gave inconsistent results and remains out of the build.

### Hosted Mac with Blood d6808653

The [independent hosted run](https://github.com/justrach/firelang/actions/runs/51977289459) used a virtual M1 with three CPUs, macOS 26.7.3 and [Blood dev at d6808653](https://github.com/anomalyco/blood/commit/d6808653dbe0ad9357189426bfdd7f770506b85d). Fire matched all 45 single-worker reference cases, including a fileless awk control. Three Blood awk results and all seven single-worker file searches failed parity. Each `bfd` search returned the same status and byte count as `fd` but a different output digest. The records cannot establish whether ordering alone explains the differences.

The single-worker session missed the closing idle threshold. The four-worker comparison never started because all ten opening windows missed the threshold. These results are separate from the M3 Ultra measurements.

### Hosted four-worker comparison with Blood 9a3e9a33

**Provisional.** In the [separate four-worker session](https://github.com/justrach/firelang/actions/runs/51989422932), `ffd` took 3.1% less time overall and won five of seven searches. Both tools matched `fd` on all seven. Omitting one round could reverse the lead. The opening CPU idle window passed at 91% minimum and 96% median. The closing window missed both thresholds at 61% and 91.5%.

The runner was a virtual M1 with three CPUs on macOS 26.7.3. Both sides requested four workers. [Fire 96f76671](https://github.com/justrach/firelang/commit/96f7667132a1829ab5f244584131afbfddc4bfea) reproduced the five hosted Fire binaries from `56e0a802` byte for byte. This run rebuilt all five Blood tools from [dev at 9a3e9a33](https://github.com/anomalyco/blood/commit/9a3e9a332fc6c3751ffc822dba5e6b77d7c20d67). It used a fresh input manifest. The results stand alone.

| Tools | Workers each | Comparable | Fire wins | Blood time ÷ Fire time | Omit one round |
|---|---:|---:|---:|---:|---:|
| ffd / bfd | 4 | 7/7 | 5/7 | 1.0319× | 0.9749–1.0803× |
| fdu / bdu | 4 | 3/3 | 0/3 | 0.9330× | 0.8862–0.9774× |
| fgrep / bgrep | 4 | 0/2 | — | — | — |

Both recursive grep comparisons failed the raw output check. All three tools agreed at one worker. At four workers Fire reproduced those bytes twice. The reference and Blood each produced different hashes on repeat. The harness retained the mismatches and excluded both timings.

[Samples, host, inputs, builds and idle logs](evidence/blood-dev-9a3e9a33/hosted-four.json) · [Proof and linked symbols](evidence/blood-dev-9a3e9a33/symbols.txt) · [Checksums](evidence/blood-dev-9a3e9a33/SHA256SUMS)

## Fire c8ec1a52 and Blood dev at 889a66e2

**Fire led in four of five tool comparisons on the shared M3 Ultra.** Both `ffd` and `bfd` matched the reference in every four-worker file search. Across two passes, `ffd` won 18 of 56 searches and took 2.2% longer overall. Blood led in both full passes. Removing any single round from the combined result still left Blood ahead.

We fetched [Blood dev at 889a66e2](https://github.com/anomalyco/blood/commit/889a66e2328fad7e34522456217e9d1ddb73f9c4) at 02:32 UTC on December 26. We built the five tools from source using Blood’s release scripts and verified the pinned 0.0.23 seed. Four of the five executables changed since the earlier build at `2be76095`. Only `bdu` retained its hash.

The [Fire build](https://github.com/justrach/firelang/commit/c8ec1a522a04b4bfadd94d469c8f1411ac83c553) reached a byte-identical compiler fixed point. The five utilities passed 132,584 applicable reference checks on this Mac, including three new cases for transferring work between search threads. We reused reference checks when the rebuilt executable and test suite were unchanged. The [hosted run](https://github.com/justrach/firelang/actions/runs/51884695489) builds and checks each utility independently.

**These timings are provisional.** Before the run, CPU idle time had a minimum of 74% and a median of 76.5%. Afterward it was 38% and 51.5%. The final window missed the shared-machine thresholds. We kept all six measured rounds of every qualifying query. The OS may cache data between processes.

### What changed since the previous measurement

- `ffd` reserves space for sibling paths together. Workers rebase the directory records they receive in place and never adopt a descriptor belonging to another worker. Two bitmaps let the ignore filter skip empty lookup buckets. It still checks possible collisions, hidden exceptions and general patterns.
- `fgrep` keeps a known first match in a complete small file and avoids reading a second time to confirm the end. It still checks binary content.
- The awk comparison now covers six public programs on [native Linux x64](../bench/dropin/README.md#independent-linux-x64-run) under a separate Blood pin. The original 120 commands for issue #156 were unavailable.

### Primary results at 889a66e2

Fire matched **136 of 136** host answers. Blood matched **128**. The six awk and two disk-usage differences are excluded from timings. Each case uses two warmups and six timed fresh processes. We divide Blood's median by Fire's median and take the geometric mean across eligible queries. **Above 1 favors Fire.** The last two rows break down the file search total by the order of the four trees.

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| fawk | 1 | 22/22 | 16/22 | 14/16 | 1.3688× | 1.3568–1.3844× |
| fjq | 1 | 22/22 | 22/22 | 20/22 | 1.8157× | 1.8091–1.8244× |
| fgrep | 1 | 24/24 | 24/24 | 22/24 | 1.1581× | 1.1507–1.1633× |
| fdu | 1 | 12/12 | 10/12 | 7/10 | 1.0317× | 1.0227–1.0466× |
| ffd | 4 | 56/56 | 56/56 | 18/56 | 0.9784× | 0.9674–0.9943× |
| ffd forward | 4 | 28/28 | 28/28 | 8/28 | 0.9675× | 0.9497–1.0017× |
| ffd reverse | 4 | 28/28 | 28/28 | 10/28 | 0.9895× | 0.9785–0.9968× |

[Samples and exclusions](evidence/blood-dev-889a66e2/samples.tsv) · [Builds](evidence/blood-dev-889a66e2/builds.json) · [CPU activity](evidence/blood-dev-889a66e2/activity.json) · [Recursive output checks](evidence/blood-dev-889a66e2/grep-checks.json) · [Proof status and linked symbols](evidence/blood-dev-889a66e2/symbols.txt)

### Additional comparisons at 889a66e2

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| ffd supplemental | 1 | 28/28 | 11/28 | 2/11 | 0.9311× | 0.9184–0.9473× |
| fdu supplemental | 4 | 12/12 | 10/12 | 6/10 | 1.0480× | 1.0232–1.0707× |
| fgrep supplemental | 4 | 1/4 | 1/4 | 0/1 | 0.9743× | 0.9631–0.9857× |
| fawk UTF-8 | 1 | 10/11 | 7/11 | 6/7 | 1.4708× | 1.4316–1.4933× |
| fjq UTF-8 | 1 | 11/11 | 11/11 | 10/11 | 1.9749× | 1.9525–1.9911× |
| fgrep UTF-8 | 1 | 12/12 | 12/12 | 9/12 | 1.1142× | 1.1050–1.1254× |
| fgrep UTF-8 | 4 | 0/2 | 0/2 | 0/0 | — | — |
| fdu UTF-8 | 1 | 3/3 | 3/3 | 2/3 | 0.9473× | 0.9232–0.9730× |
| fdu UTF-8 | 4 | 3/3 | 3/3 | 3/3 | 1.0910× | 1.0226–1.1730× |
| ffd UTF-8 | 1 | 7/7 | 0/7 | 0/0 | — | — |

The only qualifying four-worker recursive grep case had no matches. The other five cases across both locales failed the byte comparison. In each case all three programs agreed at one worker. Fire repeated its serial bytes at four workers, while ripgrep and Blood each produced different bytes from one parallel invocation to the next. We kept those hashes and excluded those timings.

Apple awk 20200816 measures the length of UTF-8 substrings in bytes. [Fire counts characters](../bench/dropin/README.md) and disagreed with the host in one UTF-8 test, as did Blood. That difference has no effect on the primary C-locale table.

### Nonempty searches and everyday awk programs

Fire and Blood matched ripgrep on four recursive fixed-string lookups that returned a matching file. Each tool had four workers. The geometric mean ratio was **0.918×**, so Fire took about 9.0% longer. The second source tree lacks both definitions. All three tools returned no match there and we excluded those four cases.

| Definition | Output | Fire median (ms) | Blood median (ms) | Blood / Fire |
|---|---|---:|---:|---:|
| LLVM context | Filename | 2,320.7 | 2,110.3 | 0.909× |
| LLVM context | Numbered line | 2,410.8 | 2,171.9 | 0.901× |
| Clang AST | Filename | 2,413.1 | 2,263.6 | 0.938× |
| Clang AST | Numbered line | 2,457.9 | 2,268.7 | 0.923× |

Both awk implementations matched the host for all six everyday programs on each of two datasets. Fire was faster in all twelve comparisons, by a geometric mean of 1.535× on the first dataset and 1.501× on the second.

These [separate measurements](evidence/blood-dev-889a66e2/supplement.json) used the same executables. The CPU idle medians were 79% before and 76% after this session, with minima of 78% and 71%. They are shared-machine results.

### Four-worker search experiment

We tested a separate `ffd` build that handled a directory's open, read and filtering steps together and avoided recounting the results in some leaf directories. It passed 5,779 applicable checks against fd 10.5.2. **We kept this experiment off main.** It missed the speed target on both sets of trees.

The earlier set covers LLVM, a second tree with Git and OpenJDK, Rust, and NetBeans. We added four projects chosen independently of the timing results. Each new tree preserves the source archive, with a small link fixture and an empty Git repository. Zephyr drops its eight tracked ignore files during export, so we restored those files by Git blob ID from the same release before any timing. The projects are distinct, though they may share vendored files.

We interleaved the two sets, then reversed the entire order. The same seven queries ran on every tree in each direction. Both tools matched all 112 host results. The overall gap was 1.7%. The new set alone was close enough to change winners when one round was omitted. The idle windows had minima of 75% and 49% and medians of 75% and 73.5%. The second window failed the threshold. The numbers remain provisional.

| Trees | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|
| New | 56/56 | 56/56 | 23/56 | 0.9965× | 0.9836–1.0028× |
| New forward | 28/28 | 28/28 | 9/28 | 0.9933× | 0.9811–1.0061× |
| New reverse | 28/28 | 28/28 | 14/28 | 0.9997× | 0.9835–1.0109× |
| Earlier | 56/56 | 56/56 | 23/56 | 0.9699× | 0.9635–0.9812× |
| Earlier forward | 28/28 | 28/28 | 16/28 | 0.9986× | 0.9838–1.0232× |
| Earlier reverse | 28/28 | 28/28 | 7/28 | 0.9421× | 0.9407–0.9450× |
| Combined | 112/112 | 112/112 | 46/112 | 0.9831× | 0.9743–0.9909× |
| Combined forward | 56/56 | 56/56 | 25/56 | 0.9959× | 0.9862–1.0126× |
| Combined reverse | 56/56 | 56/56 | 21/56 | 0.9705× | 0.9625–0.9763× |
| spark | 14/14 | 14/14 | 4/14 | 0.9555× | 0.9519–0.9638× |
| original | 14/14 | 14/14 | 4/14 | 0.9565× | 0.9244–0.9803× |
| runtime | 14/14 | 14/14 | 7/14 | 1.0085× | 0.9774–1.0239× |
| replica | 14/14 | 14/14 | 6/14 | 0.9703× | 0.9464–0.9933× |
| godot | 14/14 | 14/14 | 8/14 | 1.0021× | 0.9949–1.0076× |
| rust | 14/14 | 14/14 | 6/14 | 0.9732× | 0.9578–0.9967× |
| zephyr | 14/14 | 14/14 | 4/14 | 1.0210× | 1.0091–1.0301× |
| netbeans | 14/14 | 14/14 | 7/14 | 0.9798× | 0.9619–0.9936× |

[All 112 comparisons](evidence/blood-dev-889a66e2/fd-experiment/samples.tsv) · [Inputs, hashes and activity](evidence/blood-dev-889a66e2/fd-experiment/session.json) · [Proof status and linked symbols](evidence/blood-dev-889a66e2/fd-experiment/symbols.txt) · [Rebuild the four new trees](evidence/blood-dev-889a66e2/fd-experiment/prepare.py)

The [experimental patch](evidence/blood-dev-889a66e2/fd-experiment/candidate.patch) contains the source and tests used for this run. Apply it with `git apply` in a separate checkout of `c8ec1a52`. To reproduce the four additional trees, copy `prepare.py`, `sources.json` and `archives.lock.json` into an empty directory outside the checkout. With Python 3.12 or newer, run `python3 -B prepare.py fetch`, then `python3 -B prepare.py build` and `python3 -B prepare.py verify`. The script writes the trees beside itself.

### Hosted Mac with Blood 889a66e2

The [macOS 26.7.3 run](https://github.com/justrach/firelang/actions/runs/51884695489) used a virtual Apple M1 with three CPUs. Four workers therefore exceeded the available CPUs. All five Fire utilities passed their applicable reference suites, including 5,757 checks for `ffd`. The separate measurement job failed because of output mismatches and busy windows. The [regression suite](https://github.com/justrach/firelang/actions/runs/51884696501) passed on macOS, Linux and Windows.

Every session waited for six samples at least 90% idle with a median of at least 95%. Only the kernel suite also met those thresholds after the run. The table shows the minimum and median idle percentages in each final window. The two host match columns count eligible file-based questions before excluding mismatches. The separate loop in awk has no input file.

| Session | Fire matched | Blood matched | Before (%) | After (%) | Timing qualified |
|---|---:|---:|---:|---:|---|
| One worker | 44/44 | 34/44 | 90 / 95 | 62 / 95 | No |
| Four workers | 10/12 | 10/12 | 91 / 97.5 | 55 / 94.5 | No |
| Everyday awk | 6/6 | 6/6 | 91 / 96.5 | 69 / 91 | No |
| Grep definitions | 4/4 | 4/4 | 91 / 95.5 | 65 / 90.5 | No |
| hbench against C | 20/20 | — | 90 / 95 | 91 / 95.5 | Yes |
| Weather against integer reference | 6/6 | — | 92 / 95 | 53 / 95 | No |

At one worker, Blood differed on three awk queries and seven file searches. At four workers, both tools matched all seven file searches. Two recursive grep queries failed the byte comparison. All three programs agreed in the serial diagnostic, and the parallel reference varied between runs.

All 20 hbench programs matched C on one warmup and five timed fresh processes per implementation. The geometric mean of C time divided by Fire time was **0.685×**. Fire led on the single-threaded and multithreaded binary trees kernels. C led on the other 18. The weather program processed 3,746,704 temperature readings, with the expected output on all six runs.

[CPU windows, samples, exclusions and builds](evidence/blood-dev-889a66e2/hosted.json) · [Checked imports, symbols and linked libraries](evidence/blood-dev-889a66e2/hosted-symbols.txt)

## Fire abc27082 and Blood dev at 1c9f7c9e

**Blood led four-worker file search by 1.2% on this Mac.** Both tools matched all 56 searches. Fire won 24. Blood led in both passes, but leaving out a single timing round can change the overall winner. The difference is small enough that we would want a quiet-machine repeat before predicting which tool will finish first elsewhere.

On December 25, 2026 at 20:21 UTC we pinned [Blood dev at 1c9f7c9e](https://github.com/anomalyco/blood/commit/1c9f7c9e9c0fb58f33ff773e462a81bbc2b7d254). We rebuilt all five apps with the upstream Apple Silicon release scripts and verified the Blood 0.0.23 compiler archive. The app versions stayed the same as in the previous run, but all five executable hashes changed. We therefore repeated the complete comparison.

We built [Fire abc27082](https://github.com/justrach/firelang/commit/abc270829f46ef983b8ad1ee4b22a05491608930) from its seed. The compiler reached a byte-identical fixed point. The local reference suites passed 132,568 checks across the five tools, excluding skips for unsupported features. Since the previous comparison, we fixed how `fdu` joins paths ending in a slash on older macOS versions. The other four Fire executables and the compiler retained their hashes.

**Ratios above 1 favor Fire.** Fire matched 136 of 136 primary reference results. Blood matched 128. The six `bawk` differences involved grouping, key counting and log summaries on the two full datasets. The two `bdu` differences involved the directory listing and depth limit on the second tree. Only queries matching the host on both sides contributed times. The last two rows split the 56 searches by traversal order.

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| fawk | 1 | 22/22 | 16/22 | 14/16 | 1.3463× | 1.3369–1.3556× |
| fjq | 1 | 22/22 | 22/22 | 20/22 | 1.8081× | 1.7812–1.8273× |
| fgrep | 1 | 24/24 | 24/24 | 23/24 | 1.1712× | 1.1669–1.1752× |
| fdu | 1 | 12/12 | 10/12 | 7/10 | 1.0391× | 1.0294–1.0638× |
| ffd | 4 | 56/56 | 56/56 | 24/56 | 0.9880× | 0.9712–1.0047× |
| ffd forward | 4 | 28/28 | 28/28 | 11/28 | 0.9878× | 0.9621–1.0120× |
| ffd reverse | 4 | 28/28 | 28/28 | 13/28 | 0.9883× | 0.9769–0.9975× |

### Additional comparisons at 1c9f7c9e

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| ffd supplemental | 1 | 28/28 | 11/28 | 1/11 | 0.9420× | 0.9320–0.9499× |
| fdu supplemental | 4 | 12/12 | 10/12 | 7/10 | 1.0186× | 1.0015–1.0337× |
| fgrep supplemental | 4 | 1/4 | 1/4 | 0/1 | 0.9300× | 0.8924–0.9680× |
| fawk UTF-8 | 1 | 10/11 | 7/11 | 6/7 | 1.4234× | 1.4146–1.4297× |
| fjq UTF-8 | 1 | 11/11 | 11/11 | 10/11 | 1.9565× | 1.9455–1.9663× |
| fgrep UTF-8 | 1 | 12/12 | 12/12 | 8/12 | 1.1313× | 1.1252–1.1358× |
| fgrep UTF-8 | 4 | 0/2 | 0/2 | 0/0 | — | — |
| fdu UTF-8 | 1 | 3/3 | 3/3 | 2/3 | 1.0207× | 1.0085–1.0353× |
| fdu UTF-8 | 4 | 3/3 | 3/3 | 2/3 | 0.9673× | 0.9229–1.0085× |
| ffd UTF-8 | 1 | 7/7 | 0/7 | 0/0 | — | — |
| ffd UTF-8 | 4 | 7/7 | 7/7 | 2/7 | 0.9540× | 0.9243–0.9844× |

CPU idle time on this shared Mac had a median of 84% before the session and 82% afterward. The minima were 82% and 56%. The last window missed even the shared-run minimum of 65%. These provisional results include every timing round. The [method](#method) explains the range in the last column.

At one worker, Blood won ten of the eleven comparable file searches. In the UTF-8 locale both awk implementations differed from Apple awk on substring length. At four workers the only qualifying grep search returned no matches. On the other five searches across both locales, all three programs agreed at one worker. Fire repeated those bytes with four workers. Both ripgrep and Blood changed their parallel output between invocations. The runner kept both sets of hashes and rejected the timings.

[Samples and exclusions](evidence/blood-dev-1c9f7c9e/samples.tsv) · [Builds](evidence/blood-dev-1c9f7c9e/builds.json) · [Host activity](evidence/blood-dev-1c9f7c9e/activity.json) · [Recursive grep checks](evidence/blood-dev-1c9f7c9e/grep-checks.json) · [Checked imports and linked symbols](evidence/blood-dev-1c9f7c9e/symbols.txt)

### What changed since the release

* [The compiler](https://github.com/justrach/firelang/commit/153575cb2055e7361280a19883b7f8ee978cf37f) now leaves loops with a changing bound out of the packed-bit optimization. The old version could count the wrong number of bits. We also removed a special case for a second update in the loop.
* [The runtime and utilities](https://github.com/justrach/firelang/commit/6c0cdbc4e0f06b994ece1058ddcc9a8945d5f0b6) handle growth of mapped buffers safely. When sharing directories across workers, `ffd` skips the records a worker will keep. It reuses space when reading ignore files and checks for EOF after short reads.
* `fawk` checks a cached entry before hashing a long key in a small array. It compares the full key, including the middle bytes. When a regular expression fails, the matcher can skip starting positions that would repeat the same unsuccessful scan.
* [The path fix](https://github.com/justrach/firelang/commit/0c6bc526b961eaa634b0c92f86122cf2c450b3e2) makes `fdu` follow the host's treatment of trailing slashes on both macOS 26 and 27.

These timings compare the complete builds. They do not measure the contribution of each change.

### Four-worker recursive grep

To measure nonempty output for [#149](https://github.com/justrach/firelang/issues/149), we ran a [separate full-tree search](../bench/dropin/README.md#optional-recursive-source-lookups) for two method definitions in LLVM 18. Each returned a single matching file, so the order of files could not affect the comparison. All four lookups matched the reference on every invocation. Blood finished first in all four. The filename lookup for the Clang method was within 0.2%.

| Search | Output | Fire median (ms) | Blood median (ms) | Ratio |
|---|---|---:|---:|---:|
| `LLVMContext::shouldDiscardValueNames` | Filename | 2185.66 | 2121.80 | 0.971× |
| `LLVMContext::shouldDiscardValueNames` | Numbered line | 2174.63 | 2043.22 | 0.940× |
| `ASTContext::PrintStats` | Filename | 2197.15 | 2194.74 | 0.999× |
| `ASTContext::PrintStats` | Numbered line | 2300.38 | 1938.76 | 0.843× |

These [separate samples](evidence/blood-dev-1c9f7c9e/grep-definitions.json) measure rare matches on the shared Mac. They leave the broad recursive searches and their exclusions intact.

We also rebuilt the historical [first-read change](https://github.com/justrach/firelang/commit/d3e061ebd24c47b3e84a8bb1426242bfd38f21f2) and its parent with the current Fire compiler. Each passed 34,425 applicable checks against the local grep. The change limited the initial read to 96 KiB. At `abc27082`, `firstSize` requests 64 KiB when a search can end on the first match and 192 KiB otherwise. On both historical builds Fire led the filename lookups and Blood led the numbered-line lookups. These are [separate runs with their own samples and disclosures](evidence/blood-dev-1c9f7c9e/grep-history.json) on the same shared Mac. We ran the parent first, so the difference between the rows could include changes in load.

| Source revision | LLVM filename | LLVM line | Clang filename | Clang line |
|---|---:|---:|---:|---:|
| Parent `92d22183` | 1.0183× | 0.9765× | 1.0089× | 0.9553× |
| First-read change `d3e061eb` | 1.0535× | 0.9714× | 1.0186× | 0.9488× |

### Six everyday awk tasks

We added a [separate single-worker comparison](../bench/dropin/README.md#optional-everyday-awk-workloads) for [#156](https://github.com/justrach/firelang/issues/156). All twelve results matched Apple awk byte for byte, including the exit status. Fire led on both datasets for each task. The original issue describes 120 x86-64 calls whose programs and inputs were unavailable. The table covers the new public examples on the shared Mac.

| Task | Original dataset | Second dataset |
|---|---:|---:|
| Trim spaces | 4.151× | 3.464× |
| Compare package names across files | 1.339× | 1.299× |
| Keep the first occurrence of each field | 1.429× | 1.497× |
| Print the first line of each file | 1.157× | 1.157× |
| Match a regular expression | 1.104× | 1.234× |
| Carry state across lines | 1.265× | 1.266× |

The [raw samples](evidence/blood-dev-1c9f7c9e/everyday-awk.json) use the same ratio and round counts as the main table. The [CPU activity log](evidence/blood-dev-1c9f7c9e/session.json) includes the unsuccessful attempts to find a quiet window.

### Compiler and weather checks

On the shared M3 Ultra, all 20 hbench kernels matched their C references. Fire led on both binary tree kernels. C led on the other 18. The geometric mean of C time divided by Fire time was 0.700×. We used one warmup and five timed processes per implementation and checked the exact result each time. The [historical compiler comparison](formal-compiler-proofs.md#native-compiler-comparisons-at-ceef58d0) separately covers unchanged kernels on ARM64 and x86-64.

The standalone weather program processed [3,746,704 NOAA observations](evidence/0.0.3.13/inputs.json) from 2023 and 2024. All six invocations on each host matched the integer reference. Median wall time was 27.02 ms on the shared M3 Ultra. A [separate macOS 26 run](https://github.com/justrach/firelang/actions/runs/51842844999) on a virtual M1 with three CPUs measured 92.52 ms. Its 30-second idle windows both passed the 90% minimum and 95% median requirements. The workflow's tool and kernel steps failed independently. This sample covers real observations, well short of a billion rows.

[Local kernel and weather samples](evidence/blood-dev-1c9f7c9e/kernels.json) · [Local imports and libraries](evidence/blood-dev-1c9f7c9e/kernel-symbols.txt) · [Hosted weather samples and imports](evidence/blood-dev-1c9f7c9e/weather-hosted.json)

### Virtual M1 on macOS 26

**With four workers, `ffd` led on five of seven searches.** The [macOS 26.7.3 run](https://github.com/justrach/firelang/actions/runs/51845194175) rebuilt Fire `abc27082` and Blood `1c9f7c9e` from source. All 132,514 applicable Fire reference checks passed. This VM exposes three CPUs, so the four workers share CPU time. It used one tree and one traversal order. We keep these results separate from the M3 Ultra measurements.

| Four-worker search | Fire median (ms) | Blood median (ms) | Blood / Fire |
|---|---:|---:|---:|
| Default | 502.20 | 499.47 | 0.9946× |
| Unrestricted | 539.15 | 613.92 | 1.1387× |
| Extension | 298.95 | 290.80 | 0.9727× |
| Symlinks | 486.69 | 527.83 | 1.0845× |
| Regular expression | 487.91 | 528.45 | 1.0831× |
| Glob | 442.92 | 477.99 | 1.0792× |
| Type and depth | 23.25 | 23.49 | 1.0103× |
| **Geometric mean of ratios** | | | **1.0504×** |

Both tools matched the reference every time. Dropping one timing round at a time gave 1.0094–1.0734×. CPU idle percentages had a minimum of 92% and a median of 95.5% before the parallel session. After it ended, they were 91% and 97.5%. These windows check load around each session. They cannot establish exclusive access during a run.

| Other workloads | Workers | Matched by both | Fire wins | Blood / Fire |
|---|---:|---:|---:|---:|
| Directory sizes | 4 | 3/3 | 2/3 | 0.9768× |
| Broad recursive grep | 4 | 0/2 | — | — |
| Separate definition lookups | 4 | 4/4 | 1/4 | 0.8724× |
| Separate everyday awk programs | 1 | 6/6 | 6/6 | 1.6314× |

The tool step failed. The general single-worker suite never launched because all ten initial idle windows were busy. Both broad recursive grep searches failed byte comparison, so neither contributed a time. The serial outputs agreed. At four workers Fire repeated the serial bytes while both ripgrep and Blood changed their output between invocations.

All five sessions that launched passed the 90% minimum and 95% median idle checks before and after measurement. All 240 hbench invocations matched C, including warmups. Fire led on both binary tree kernels. The geometric mean of C time divided by Fire time across all 20 kernels was 0.694×. The weather program matched the integer reference in all six invocations and took 71.12 ms at the median of five timed processes.

[Host, inputs, activity and samples](evidence/blood-dev-1c9f7c9e/hosted.json) · [Imports, symbols and libraries](evidence/blood-dev-1c9f7c9e/hosted-symbols.txt)

#### Single-worker follow-up

We collected the missing single-worker results in a [separate run at `5781bc9d`](https://github.com/justrach/firelang/actions/runs/51852616111). It rebuilt both sets of utilities, fetched the public split again and repeated all five reference suites. The corpus manifest, Fire compiler and ten utility hashes matched the first hosted run.

Fire matched all **44 file-based queries**. Blood matched 34. Blood differed on three awk queries and all seven single-worker file searches. Both tools also matched on the fileless awk loop, which we exclude from the comparison.

The runner waited 21 windows for a quiet start. CPU idle time reached a minimum of 92% and a median of 95.5% before the run. It fell to a minimum of 69% and a median of 92% afterward. The session failed the postflight check, so we publish no single-worker speed estimate from this run.

[Single-worker results and activity](evidence/blood-dev-1c9f7c9e/hosted-single.json) · [Single-worker imports and symbols](evidence/blood-dev-1c9f7c9e/hosted-single-symbols.txt)

## Fire ceef58d0 and Blood dev at 2db32543

**At four workers, `bfd` led `ffd` by 0.8% overall.** Both matched all 56 reference searches. Fire won 24 of them. The forward pass was nearly even. Blood led the reverse pass and kept a small overall lead when we omitted any one timing round. Other applications were active on this Mac, so a difference this small may change on another host.

We built [Fire ceef58d0](https://github.com/justrach/firelang/commit/ceef58d0654f39b47593033e0cea453b4c672da7) from the C seed. Stages two and three produced identical compiler objects. All five native release builds passed the local reference suites with 132,557 checks in total. The suites skip some features unavailable in the host tools.

We fetched [Blood dev at 2db32543](https://github.com/anomalyco/blood/commit/2db3254393de0df409b36ac396cd2fce1dbc3446) and built all five utilities from source on Apple Silicon. The build began on December 25, 2026 at 19:24 UTC. This revision pins Blood 0.0.23. The five app version strings stayed the same as in the earlier comparison below, but all five executable hashes changed. Both projects changed between comparisons, so the timings cannot isolate the effect of either project’s changes.

Fire matched 136 of 136 primary file queries. Blood matched 128. The six awk and two du exclusions affected the same queries as in the earlier comparison. **A ratio above 1 favors Fire.** The last two rows break down the four-worker result by traversal order.

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| fawk | 1 | 22/22 | 16/22 | 14/16 | 1.3597× | 1.3539–1.3668× |
| fjq | 1 | 22/22 | 22/22 | 20/22 | 1.8063× | 1.7968–1.8105× |
| fgrep | 1 | 24/24 | 24/24 | 23/24 | 1.1713× | 1.1665–1.1743× |
| fdu | 1 | 12/12 | 10/12 | 10/10 | 1.0457× | 1.0367–1.0628× |
| ffd | 4 | 56/56 | 56/56 | 24/56 | 0.9920× | 0.9792–0.9972× |
| ffd forward | 4 | 28/28 | 28/28 | 12/28 | 1.0008× | 0.9849–1.0141× |
| ffd reverse | 4 | 28/28 | 28/28 | 12/28 | 0.9832× | 0.9708–1.0097× |

### Additional comparisons at 2db32543

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| ffd supplemental | 1 | 28/28 | 11/28 | 0/11 | 0.9307× | 0.9264–0.9360× |
| fdu supplemental | 4 | 12/12 | 10/12 | 9/10 | 1.0657× | 1.0395–1.0918× |
| fgrep supplemental | 4 | 1/4 | 1/4 | 0/1 | 0.9755× | 0.9406–1.0122× |
| fawk UTF-8 | 1 | 10/11 | 7/11 | 6/7 | 1.4196× | 1.4129–1.4270× |
| fjq UTF-8 | 1 | 11/11 | 11/11 | 10/11 | 1.9265× | 1.9141–1.9365× |
| fgrep UTF-8 | 1 | 12/12 | 12/12 | 11/12 | 1.1312× | 1.1201–1.1421× |
| fgrep UTF-8 | 4 | 0/2 | 0/2 | 0/0 | — | — |
| fdu UTF-8 | 1 | 3/3 | 3/3 | 3/3 | 1.0487× | 1.0431–1.0544× |
| fdu UTF-8 | 4 | 3/3 | 3/3 | 3/3 | 1.0331× | 0.9926–1.0643× |
| ffd UTF-8 | 1 | 7/7 | 0/7 | 0/0 | — | — |
| ffd UTF-8 | 4 | 7/7 | 7/7 | 2/7 | 0.9405× | 0.8737–1.0099× |

The shared Mac had 78% median CPU idle time before the session and 79% afterward. The minimum dropped from 66% to 63%, below our 65% postflight target. We kept all rounds and treat the figures as provisional.

Only a search with no matches qualified for the four-worker grep timing. For each of the five rejected searches across both locales, we recorded a second parallel invocation and a serial invocation. All three programs agreed on the serial bytes. Fire repeated those bytes at four workers. Blood’s parallel output changed between invocations for all five searches and ripgrep’s changed for four. The extra invocations are untimed. We never sort grep output. In UTF-8, Fire and Blood both differed from Apple awk on substring length.

[All samples and exclusions](evidence/blood-dev-2db32543/samples.tsv) · [Executable hashes](evidence/blood-dev-2db32543/builds.json) · [Host activity](evidence/blood-dev-2db32543/activity.json) · [Grep output checks](evidence/blood-dev-2db32543/grep-checks.json) · [Proof status and linked symbols](evidence/blood-dev-2db32543/symbols.txt)

## Fire 0.0.3.13 release and Blood dev at d2699931

**Four-worker file search was close.** Both programs matched `fd` in all 56 searches. Blood led the first pass and Fire led the reverse pass. Across the two passes `bfd` took 0.47% less time on average. Omitting one timing round can change the winner. [The stable comparison](measurements-0.0.3.13.md) used a different Blood build.

We extracted the published [Fire utilities](https://github.com/justrach/firelang/releases/tag/v0.0.3.13). The compiler and tools were unchanged at [23d0280e](https://github.com/justrach/firelang/commit/23d0280ea9e30750996345d95c9ed2cda4dc8647). Fire passed 132,546 checks in the five local reference suites. These counts exclude unavailable host features, including eight comparisons skipped by Apple jq.

We built [Blood d2699931](https://github.com/anomalyco/blood/commit/d2699931adde5abe76b1e0c50d20e2c7d8795d18) from a clean checkout with the upstream macOS release scripts. Blood pins compiler 0.0.22 in this revision. A second clean build reproduced all five executable hashes. The original snapshot at `85250b20` also produced identical binaries. The tools were `bawk` 0.2.0 from `apps/bawk2`, `bjq` 0.1.2, `bgrep` 0.1.9, `bdu` 0.1.3 and `bfd` 0.1.5.

Fire matched 136 of 136 primary file queries. Blood matched 128. The six awk mismatches involved grouping CSV records, counting keys and summarizing logs on two datasets. Both tools exited successfully and wrote the same number of bytes, but Blood’s bytes differed from Apple awk. The two disk usage differences involved the directory listing and depth queries on the second tree.

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| fawk | 1 | 22/22 | 16/22 | 13/16 | 1.3384× | 1.3354–1.3441× |
| fjq | 1 | 22/22 | 22/22 | 20/22 | 1.7875× | 1.7598–1.8234× |
| fgrep | 1 | 24/24 | 24/24 | 21/24 | 1.1685× | 1.1655–1.1731× |
| fdu | 1 | 12/12 | 10/12 | 10/10 | 1.0431× | 1.0377–1.0482× |
| ffd | 4 | 56/56 | 56/56 | 23/56 | 0.9953× | 0.9898–1.0061× |
| ffd forward | 4 | 28/28 | 28/28 | 10/28 | 0.9845× | 0.9796–0.9911× |
| ffd reverse | 4 | 28/28 | 28/28 | 13/28 | 1.0062× | 0.9965–1.0240× |

The last two rows break down the same 56 searches by traversal order. Only the combined row counts toward the primary result.

### Additional comparisons

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| ffd supplemental | 1 | 28/28 | 11/28 | 0/11 | 0.9185× | 0.9096–0.9267× |
| fdu supplemental | 4 | 12/12 | 10/12 | 5/10 | 1.0049× | 0.9962–1.0174× |
| fgrep supplemental | 4 | 1/4 | 1/4 | 0/1 | 0.8900× | 0.8687–0.9121× |
| fawk UTF-8 | 1 | 10/11 | 7/11 | 6/7 | 1.4094× | 1.4039–1.4148× |
| fjq UTF-8 | 1 | 11/11 | 11/11 | 10/11 | 1.9493× | 1.8905–1.9924× |
| fgrep UTF-8 | 1 | 12/12 | 12/12 | 11/12 | 1.1359× | 1.1277–1.1448× |
| fgrep UTF-8 | 4 | 0/2 | 0/2 | 0/0 | — | — |
| fdu UTF-8 | 1 | 3/3 | 3/3 | 2/3 | 1.0260× | 1.0095–1.0430× |
| fdu UTF-8 | 4 | 3/3 | 3/3 | 3/3 | 1.0659× | 1.0380–1.0939× |
| ffd UTF-8 | 1 | 7/7 | 0/7 | 0/0 | — | — |
| ffd UTF-8 | 4 | 7/7 | 7/7 | 2/7 | 0.9807× | 0.9454–1.0060× |

The single-worker search results qualified on just 11 of 28 queries. Blood won all 11. Recursive grep at four workers qualified on one of four queries in the C locale and neither UTF-8 query. Output order varies across parallel processes. We require byte equality for grep and report no speed ratio for rejected rows. Apple awk counts bytes in UTF-8 substring and length operations where Fire counts characters.

[Raw samples and excluded rows](evidence/blood-dev-d2699931/samples.tsv) · [Build hashes and host activity](evidence/blood-dev-d2699931/builds.json) · [Checked Fire imports and linked symbols](evidence/blood-dev-d2699931/symbols.txt)

## Method

**Ratios above 1 favor Fire.** Each query contributes the median Blood time divided by the median Fire time. We take the geometric mean with equal weight per query and dataset. The range repeats that calculation six times, dropping one round each time. It measures sensitivity to individual rounds. This was a shared Mac. For the earlier release comparison the preflight CPU idle median was 76.5% and the postflight median was 80.5%.

The [public inputs](evidence/0.0.3.13/inputs.json) match the earlier release study. We used both full datasets for awk, jq and grep. We used four source trees for du and fd, repeating file search with four workers in both tree orders. The primary locale was C. Separate UTF-8 checks used the first dataset. The fileless awk loop remains in the raw data only.

The [normalized harness](../bench/dropin/bench_normalized.py) launches a fresh process for every observation, rotates launch order and uses two warmups and six timed rounds. The operating system may cache file pages. The M3 Ultra used fd 10.5.2, ripgrep 15.1.0, Apple jq 1.7.1, Apple awk and macOS du. The hosted Mac at Blood `889a66e2` used ripgrep 16.0.0. At four workers macOS du provides reference output only. The harness checks stdout and exit status against the reference before and during timing. Only unordered parallel fd output is sorted. A failed comparison contributes no timing and no win to either side.

To repeat the source build, follow the [Apple Silicon instructions](../bench/dropin/README.md#build-blood-from-source-on-apple-silicon-or-linux-x64) with the full commit ID. Check each executable against the recorded hashes. Fire’s axioms describe the foreign code each checked program trusts. The C shims themselves are outside the proof.
