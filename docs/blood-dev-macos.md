# Fire and Blood built from source on Apple Silicon

We ran these comparisons on an M3 Ultra with 28 logical CPUs and macOS 27.0. Each run identifies its exact Fire and Blood builds. Results can change with either project or the load on the Mac.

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

**Ratios above 1 favor Fire.** Each query contributes the median Blood time divided by the median Fire time. We take the geometric mean with equal weight per query and dataset. The range repeats that calculation six times, dropping one round each time. It measures sensitivity to individual rounds. This was a shared Mac. The preflight CPU idle median was 76.5%, and the postflight median was 80.5%.

The [public inputs](evidence/0.0.3.13/inputs.json) match the earlier release study. We used both full datasets for awk, jq and grep. We used four source trees for du and fd, repeating file search with four workers in both tree orders. The primary locale was C. Separate UTF-8 checks used the first dataset. The fileless awk loop remains in the raw data only.

The [normalized harness](../bench/dropin/bench_normalized.py) launches a fresh process for every observation, rotates launch order and uses two warmups and six timed rounds. The operating system may cache file pages. The host utilities included fd 10.5.2, ripgrep 15.1.0, Apple jq 1.7.1, Apple awk and macOS du. The latter provides reference output only in the four-worker comparison. The harness checks stdout and exit status against the reference before and during timing. Only unordered parallel fd output is sorted. A failed comparison contributes no timing and no win to either side.

To repeat the source build, follow the [Apple Silicon instructions](../bench/dropin/README.md#build-blood-from-source-on-apple-silicon) with the full commit ID. Check each executable against the recorded hashes. Fire’s axioms describe the foreign code each checked program trusts. The C shims themselves are outside the proof.
