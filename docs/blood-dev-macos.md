# Fire and Blood built from source on Apple Silicon

The main comparisons use an M3 Ultra with 28 logical CPUs and macOS 27.0. A [second Mac](#virtual-m1-on-macos-26) ran a smaller comparison on macOS 26. Each run identifies its exact Fire and Blood builds. Results can change with either project or the load on the Mac.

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

The [normalized harness](../bench/dropin/bench_normalized.py) launches a fresh process for every observation, rotates launch order and uses two warmups and six timed rounds. The operating system may cache file pages. The host utilities included fd 10.5.2, ripgrep 15.1.0, Apple jq 1.7.1, Apple awk and macOS du. The latter provides reference output only in the four-worker comparison. The harness checks stdout and exit status against the reference before and during timing. Only unordered parallel fd output is sorted. A failed comparison contributes no timing and no win to either side.

To repeat the source build, follow the [Apple Silicon instructions](../bench/dropin/README.md#build-blood-from-source-on-apple-silicon-or-linux-x64) with the full commit ID. Check each executable against the recorded hashes. Fire’s axioms describe the foreign code each checked program trusts. The C shims themselves are outside the proof.
