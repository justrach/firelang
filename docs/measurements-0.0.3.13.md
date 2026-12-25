# Fire 0.0.3.13 measurements

## Release builds on Apple Silicon

We built the tools twice on an M3 Ultra using the same Fire compiler. The local build targets macOS 27. The utilities archive uses Zig 0.15.2 to target macOS 13 and later.

**A ratio above 1 favors Fire.** For each query we divided median Blood time by median Fire time. The table shows the geometric mean across comparable queries. We used the C locale with two warmups and six fresh timed processes per program. The range shows what happens when we drop one round at a time. Each build matched the reference output and exit status on all 136 primary queries. Two `bdu` results differed from the host on each build, leaving 134 comparable queries.

| Tool | Workers | Archive wins | Archive ratio | Archive omitting one round | Local ratio |
|---|---:|---:|---:|---:|---:|
| fawk | 1 | 20/22 | 1.5312× | 1.5176–1.5410× | 1.5284× |
| fjq | 1 | 21/22 | 2.0743× | 2.0659–2.0864× | 2.0579× |
| fgrep | 1 | 23/24 | 1.3410× | 1.3350–1.3448× | 1.3001× |
| fdu | 1 | 10/10 | 1.0540× | 1.0494–1.0658× | 1.0531× |
| ffd | 4 | 31/56 | 1.0090× | 1.0005–1.0180× | 1.0102× |

The four-worker file search was close. The packaged `ffd` led `bfd` by about 0.9% overall and won 31 of 56 searches. Omitting a single timing round can reverse the first pass. On the separate UTF-8 run over one tree, `bfd` led at four workers. It also led on the comparable single-worker searches in the C locale.

We measured the archive built from [`398bc475`](https://github.com/justrach/firelang/commit/398bc47521a09ab5343a15ce3f8251cac6bf5ca9), then fixed `fdu` for negative depths, bracket patterns, invalid block sizes, file thresholds and filename display on macOS through [`525dcc17`](https://github.com/justrach/firelang/commit/525dcc17bb54f51ae3c0d784004de1fa8a8604e1). We verified that the compiler and the four other executables in each build still had the same hashes. We repeated all `fdu` comparisons for both builds. The table uses these new results. Before those fixes the archive scored 1.0439× for `fdu` and the local build scored 1.0255×. The intermediate local and archive builds scored 1.0473× and 1.1003× respectively. Load varied, so the change in timings cannot be attributed to the fixes.

[Release samples](evidence/0.0.3.13/macos-release.tsv) include the whole first archive run (`package-before-fdu`) and the intermediate builds (suffix `9513c711`) before the filename display fix, plus both final repeats (`native-fdu`, `package-fdu`). The [release disclosures](evidence/0.0.3.13/macos-release-symbols.txt) list the hashes, proof status, imported functions, symbols and libraries. The original local run below has its own [samples](evidence/0.0.3.13/timings.tsv). Median CPU idle time was 71% during the archive run, 69% during the local repeat and 70% during the archive repeat.

### Additional archive results

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| ffd forward | 4 | 28/28 | 28/28 | 14/28 | 1.0008× | 0.9930–1.0085× |
| ffd reverse | 4 | 28/28 | 28/28 | 17/28 | 1.0172× | 1.0058–1.0289× |
| ffd supplemental | 1 | 28/28 | 11/28 | 2/11 | 0.9619× | 0.9588–0.9642× |
| fgrep supplemental | 4 | 1/4 | 1/4 | 1/1 | 1.0127× | 0.9967–1.0289× |
| fawk UTF-8 | 1 | 10/11 | 10/11 | 10/10 | 1.3612× | 1.3550–1.3639× |
| fjq UTF-8 | 1 | 11/11 | 11/11 | 10/11 | 2.3809× | 2.3697–2.3868× |
| fgrep UTF-8 | 1 | 12/12 | 12/12 | 11/12 | 1.2935× | 1.2901–1.2968× |
| fgrep UTF-8 | 4 | 0/2 | 0/2 | 0/0 | — | — |
| ffd UTF-8 | 1 | 7/7 | 0/7 | 0/0 | — | — |
| ffd UTF-8 | 4 | 7/7 | 7/7 | 3/7 | 0.9820× | 0.9636–1.0016× |
| fdu supplemental | 4 | 12/12 | 10/12 | 7/10 | 1.0383× | 1.0163–1.0632× |
| fdu UTF-8 | 1 | 3/3 | 3/3 | 3/3 | 1.0482× | 1.0284–1.0702× |
| fdu UTF-8 | 4 | 3/3 | 3/3 | 2/3 | 1.0417× | 0.9927–1.0956× |

The two `ffd` passes contribute to the primary four-worker result. For the final local `fdu` build, the supplemental four-worker ratio was 1.0292× in C. In UTF-8 it was 1.0148× at both one and four workers. All other rows above are separate. A dash indicates that no timings qualified. The reference and exclusion rules are the same as in the original run.

## Original local build

We built [`2f97e575`](https://github.com/justrach/firelang/commit/2f97e5752db18bb208bb24d042ab3fe1520c53f4) from its C seed on an Apple M3 Ultra. The second and third compiler stages produced identical objects. After the packaging script change we rebuilt from the seed and verified identical SHA-256 digests for the compiler and all five tools. Lean checked 50 proof files. The audit located all 109 cited functions in the compiler. [These proofs](formal-compiler-proofs.md) cover models of specific transformations. The five checked Fire tools led their primary macOS comparisons on aggregate and matched all 136 reference outputs and exit codes. Smaller differences, particularly for `ffd`, call for caution on other machines.

### Five tools on macOS

**Blood time divided by Fire time, higher favors Fire.** The first five rows are the primary comparisons. The next two break down the two passes for `ffd`. The remaining rows give separate results for other worker counts and the US English UTF-8 locale.

| Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---:|---:|---:|---:|---:|---:|
| fawk | 1 | 22/22 | 22/22 | 21/22 | 1.5284× | 1.5199–1.5380× |
| fjq | 1 | 22/22 | 22/22 | 20/22 | 2.0579× | 2.0272–2.0959× |
| fgrep | 1 | 24/24 | 24/24 | 23/24 | 1.3001× | 1.2907–1.3106× |
| fdu | 1 | 12/12 | 10/12 | 7/10 | 1.0255× | 1.0099–1.0420× |
| ffd | 4 | 56/56 | 56/56 | 28/56 | 1.0102× | 1.0055–1.0107× |
| ffd forward | 4 | 28/28 | 28/28 | 14/28 | 1.0015× | 0.9827–1.0151× |
| ffd reverse | 4 | 28/28 | 28/28 | 14/28 | 1.0190× | 1.0054–1.0288× |
| ffd supplemental | 1 | 28/28 | 11/28 | 3/11 | 1.0032× | 0.9479–1.0489× |
| fdu supplemental | 4 | 12/12 | 10/12 | 7/10 | 0.9876× | 0.9679–1.0293× |
| fgrep supplemental | 4 | 1/4 | 1/4 | 1/1 | 1.0780× | 1.0050–1.1656× |
| fawk UTF-8 | 1 | 10/11 | 10/11 | 10/10 | 1.3869× | 1.3422–1.4369× |
| fjq UTF-8 | 1 | 11/11 | 11/11 | 10/11 | 2.3069× | 2.2956–2.3216× |
| fgrep UTF-8 | 1 | 12/12 | 12/12 | 11/12 | 1.2932× | 1.2895–1.2999× |
| fgrep UTF-8 | 4 | 0/2 | 0/2 | 0/0 | — | — |
| fdu UTF-8 | 1 | 3/3 | 3/3 | 2/3 | 1.0120× | 0.9928–1.0317× |
| fdu UTF-8 | 4 | 3/3 | 3/3 | 1/3 | 1.0197× | 0.9864–1.0498× |
| ffd UTF-8 | 1 | 7/7 | 0/7 | 0/0 | — | — |
| ffd UTF-8 | 4 | 7/7 | 7/7 | 1/7 | 0.9375× | 0.9169–0.9691× |

The first four-worker file search pass was close enough that dropping one round changes the winner. The combined ratio was **1.0102×**, with each tool winning 28 of 56 comparisons. On the separate UTF-8 run over one tree, `ffd` won one of seven and `bfd` led overall. At four workers the supplemental `fdu` ratio was below 1 and its range included 1.

### Reading the measurements

- [The comparison runner](../bench/dropin/bench_normalized.py) launched a fresh process for each question, with two warmups and six rotating timed rounds. The OS could cache file pages. Other applications ran on the 28-core Mac. System load varied, with median CPU idle time of 59% in the background samples. Small leads may change on another run.
- We took the median of each program’s six times and the geometric mean of the resulting ratios. The final column shows the range after removing one round at a time. This is a sensitivity check. It gives no confidence level. Win counts use all six rounds. Dropping a round could reverse 28 of 134 comparable primary Mac results, including 14 wins for each tool family. No individual Linux comparison changed winner in this check.
- Fire and Blood used the same input, locale and worker count. The main locale was C. The comparison used stable macOS ARM64 binaries of bawk 0.1.3, bjq 0.1.2, bgrep 0.1.9, bdu 0.1.3 and bfd 0.1.5. Check [the pinned downloads](../bench/dropin/fetch_blood.py) and the [conformance suites](../bench/dropin/README.md).
- The [input manifests](evidence/0.0.3.13/inputs.json) identify the public files and hashes. The original set includes Ubuntu Jammy packages, LLVM 18.1.8, npm and Cargo records, flights and a generated log. The replica uses Debian Trixie packages, Git 2.45.2, OpenJDK 17, other npm and Cargo packages, different flight data, and a NASA access log. Rust 1.85.1 and NetBeans 25 supplied two more trees. The primary four-worker Mac `fd` comparison covered the four trees in both orders. Only parallel `fd` listings used line sorting. The file-free awk loop is outside the file comparison.
- We excluded an entire timing row on any mismatch. The host columns count all comparisons, including excluded ones. The wins column counts only comparable rows. The [sample table](evidence/0.0.3.13/timings.tsv) includes per-program stdout digests, exit codes and every retained timing. The [CLI disclosure](evidence/0.0.3.13/cli-symbols.txt) includes axioms, symbol tables and dynamic libraries.
- On recursive grep searches with four workers, Fire preserved the single-worker reference bytes. The four-worker reference produced different bytes on the nonempty cases. We kept the failures visible and excluded those times. The one eligible macOS recursive grep comparison with four workers returned empty stdout.
- Apple awk 20200816 counts bytes in the UTF-8 substring test. Both `fawk` and `bawk` produced the same digest and differed from Apple awk. For example, under `en_US.UTF-8`, `length("é日a")` returns 6 in Apple awk and 3 in `fawk`. Both return 6 under `LC_ALL=C`. The Mac reference programs also included the system grep, du and jq (1.7.1-apple), fd 10.5.2 and ripgrep 15.1.0.
- A file search can finish before the sorting deadline in one program and after it in another. On both Linux runners, `ffd`'s single-worker output on its two mismatches (`fd-symlinks` and `fd-glob`) matched the four-worker sorted reference digest. We left the single-worker results in their original order.

### Flat package records

These extra single-worker queries use 58,923 Ubuntu and 68,200 Debian package records in two encodings. Each pair must produce the same reference bytes. Each question has its own ratio and stays outside the primary score.

Two general changes reduce repeated work. `fjq` can [look up the fields needed by a filter in one pass](https://github.com/justrach/firelang/commit/8ec19bb7) and [check the extent of an object once when its keys are known](https://github.com/justrach/firelang/commit/8d47801a). These ratios compare the current tools. They do not isolate the effect of either change.

| Dataset | Workload | Blood / Fire | Reference check |
|---|---|---:|---|
| original | jq-flat-select-ndjson | 1.0899× | Both matched |
| original | jq-flat-select-array | 4.1832× | Both matched |
| original | jq-flat-project-ndjson | 1.0514× | Both matched |
| original | jq-flat-project-array | 1.4456× | Both matched |
| replica | jq-flat-select-ndjson | 1.0921× | Both matched |
| replica | jq-flat-select-array | 4.3031× | Both matched |
| replica | jq-flat-project-ndjson | 1.0384× | Both matched |
| replica | jq-flat-project-array | 1.5026× | Both matched |

### Slower or rejected Mac comparisons

| Dataset | Workload | Workers | Outcome |
|---|---|---:|---|
| fd original | fd-default | 4 | 0.9798× |
| fd original | fd-symlinks | 4 | 0.8839× |
| fd original | fd-regex | 4 | 0.9456× |
| fd replica | fd-extension | 4 | 0.9454× |
| fd replica | fd-symlinks | 4 | 0.9908× |
| fd replica | fd-regex | 4 | 0.7364× |
| fd replica | fd-glob | 4 | 0.8491× |
| fd rust | fd-unrestricted | 4 | 0.9719× |
| fd rust | fd-extension | 4 | 0.9998× |
| fd rust | fd-type-depth | 4 | 0.9572× |
| fd netbeans | fd-unrestricted | 4 | 0.9374× |
| fd netbeans | fd-extension | 4 | 0.8420× |
| fd netbeans | fd-symlinks | 4 | 0.8794× |
| fd netbeans | fd-type-depth | 4 | 0.9233× |
| confirm original | fd-unrestricted | 4 | 0.9007× |
| confirm original | fd-symlinks | 4 | 0.9679× |
| confirm original | fd-regex | 4 | 0.9592× |
| confirm original | fd-glob | 4 | 0.8619× |
| confirm replica | fd-extension | 4 | 0.9621× |
| confirm replica | fd-symlinks | 4 | 0.9830× |
| confirm rust | fd-unrestricted | 4 | 0.9566× |
| confirm rust | fd-extension | 4 | 0.8653× |
| confirm rust | fd-regex | 4 | 0.9699× |
| confirm netbeans | fd-default | 4 | 0.9551× |
| confirm netbeans | fd-unrestricted | 4 | 0.9412× |
| confirm netbeans | fd-extension | 4 | 0.9522× |
| confirm netbeans | fd-symlinks | 4 | 0.8874× |
| confirm netbeans | fd-type-depth | 4 | 0.9860× |
| all original | awk-literal-filter | 1 | 0.9917× |
| all original | jq-identity-compact | 1 | 0.9897× |
| all original | grep-regex-noliteral | 1 | 0.8928× |
| all original | fd-default | 1 | Blood differs |
| all original | fd-unrestricted | 1 | Blood differs |
| all original | fd-extension | 1 | Blood differs |
| all original | fd-symlinks | 1 | Blood differs |
| all original | fd-regex | 1 | Blood differs |
| all original | fd-glob | 1 | Blood differs |
| all original | fd-type-depth | 1 | Blood differs |
| all original | du-depth | 1 | 0.9514× |
| all replica | jq-nested | 1 | 0.8232× |
| all replica | fd-default | 1 | Blood differs |
| all replica | fd-unrestricted | 1 | Blood differs |
| all replica | fd-extension | 1 | 0.9298× |
| all replica | fd-symlinks | 1 | 0.9518× |
| all replica | fd-regex | 1 | Blood differs |
| all replica | fd-glob | 1 | 0.9936× |
| all replica | fd-type-depth | 1 | Blood differs |
| all replica | du-directories | 1 | Blood differs |
| all replica | du-depth | 1 | Blood differs |
| all rust | fd-default | 1 | Blood differs |
| all rust | fd-unrestricted | 1 | Blood differs |
| all rust | fd-extension | 1 | 0.9827× |
| all rust | fd-symlinks | 1 | 0.9688× |
| all rust | fd-type-depth | 1 | Blood differs |
| all netbeans | fd-default | 1 | Blood differs |
| all netbeans | fd-unrestricted | 1 | Blood differs |
| all netbeans | fd-extension | 1 | 0.9584× |
| all netbeans | fd-symlinks | 1 | 0.9317× |
| all netbeans | fd-glob | 1 | 0.9206× |
| all netbeans | fd-type-depth | 1 | Blood differs |
| all netbeans | du-summary | 1 | 0.9678× |
| all netbeans | du-directories | 1 | 0.9932× |
| extra original | grep-tree-list | 4 | Fire differs, Blood differs |
| extra original | grep-tree-lines | 4 | Fire differs, Blood differs |
| extra original | du-depth | 4 | 0.9948× |
| extra replica | grep-tree-list | 4 | Fire differs, Blood differs |
| extra replica | du-summary | 4 | 0.7820× |
| extra replica | du-directories | 4 | Blood differs |
| extra replica | du-depth | 4 | Blood differs |
| extra netbeans | du-directories | 4 | 0.9234× |
| utf8 original | awk-substr-length | 1 | Fire differs, Blood differs |
| utf8 original | jq-identity-compact | 1 | 0.9490× |
| utf8 original | grep-regex-noliteral | 1 | 0.8816× |
| utf8 original | fd-default | 1 | Blood differs |
| utf8 original | fd-unrestricted | 1 | Blood differs |
| utf8 original | fd-extension | 1 | Blood differs |
| utf8 original | fd-symlinks | 1 | Blood differs |
| utf8 original | fd-regex | 1 | Blood differs |
| utf8 original | fd-glob | 1 | Blood differs |
| utf8 original | fd-type-depth | 1 | Blood differs |
| utf8 original | du-depth | 1 | 0.9528× |
| utf8 original | grep-tree-list | 4 | Fire differs, Blood differs |
| utf8 original | grep-tree-lines | 4 | Fire differs, Blood differs |
| utf8 original | fd-default | 4 | 0.9488× |
| utf8 original | fd-unrestricted | 4 | 0.9123× |
| utf8 original | fd-symlinks | 4 | 0.8665× |
| utf8 original | fd-regex | 4 | 0.8768× |
| utf8 original | fd-glob | 4 | 0.8618× |
| utf8 original | fd-type-depth | 4 | 0.9711× |
| utf8 original | du-summary | 4 | 0.9838× |
| utf8 original | du-directories | 4 | 0.9950× |

## Hosted Linux results

The [Linux run](https://github.com/justrach/firelang/actions/runs/51762972894) used the public held-out split. Both Ubuntu 24.04 runners passed the available cases in all five differential suites. Cases that require mounts or running without `/proc` were skipped for lack of privileges. Each host had four virtual CPUs, Neoverse V3 for ARM64 and Xeon Platinum 8370C for x64. The stable Blood downloads had the same version numbers as on the Mac. Linux references included fd 10.5.2, ripgrep 14.1.0 and jq 1.7. The comparison jobs reported failure because some outputs differed, so the tables retain the valid rows and name every excluded one. A dash means no valid timing. A range spanning 1 indicates a close result. The Linux disclosures use `.nm` and `.readelf` for the timed executables. The extra `.unstripped.nm` tables come from separate development builds.

### Linux ARM64

| Locale | Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---|---:|---:|---:|---:|---:|---:|
| C | fawk | 1 | 11/11 | 8/11 | 8/8 | 1.4900× | 1.4867–1.4952× |
| C | fjq | 1 | 11/11 | 11/11 | 11/11 | 3.6595× | 3.6482–3.6779× |
| C | fgrep | 1 | 12/12 | 12/12 | 12/12 | 1.3668× | 1.3632–1.3733× |
| C | fdu | 1 | 3/3 | 3/3 | 3/3 | 1.0725× | 1.0636–1.0791× |
| C | ffd | 1 | 5/7 | 0/7 | 0/0 | — | — |
| C | fgrep | 4 | 0/2 | 0/2 | 0/0 | — | — |
| C | fdu | 4 | 3/3 | 3/3 | 3/3 | 1.1219× | 1.1096–1.1329× |
| C | ffd | 4 | 7/7 | 7/7 | 7/7 | 1.2897× | 1.2830–1.2948× |
| C.UTF-8 | fawk | 1 | 11/11 | 8/11 | 8/8 | 1.5159× | 1.5114–1.5195× |
| C.UTF-8 | fjq | 1 | 11/11 | 11/11 | 11/11 | 3.6533× | 3.6485–3.6583× |
| C.UTF-8 | fgrep | 1 | 12/12 | 12/12 | 12/12 | 1.3766× | 1.3696–1.3797× |
| C.UTF-8 | fdu | 1 | 3/3 | 3/3 | 3/3 | 1.0700× | 1.0667–1.0735× |
| C.UTF-8 | ffd | 1 | 5/7 | 0/7 | 0/0 | — | — |
| C.UTF-8 | fgrep | 4 | 0/2 | 0/2 | 0/0 | — | — |
| C.UTF-8 | fdu | 4 | 3/3 | 3/3 | 3/3 | 1.1261× | 1.1244–1.1300× |
| C.UTF-8 | ffd | 4 | 7/7 | 7/7 | 7/7 | 1.3159× | 1.3084–1.3232× |

#### Rejected comparisons

| Locale | Workers | Workload | Differed from host |
|---|---:|---|---|
| C | 1 | awk-csv-group | Blood |
| C | 1 | awk-count-key | Blood |
| C | 1 | awk-log-stats | Blood |
| C | 1 | fd-default | Blood |
| C | 1 | fd-unrestricted | Blood |
| C | 1 | fd-extension | Blood |
| C | 1 | fd-symlinks | Fire, Blood |
| C | 1 | fd-regex | Blood |
| C | 1 | fd-glob | Fire, Blood |
| C | 1 | fd-type-depth | Blood |
| C | 4 | grep-tree-list | Fire, Blood |
| C | 4 | grep-tree-lines | Fire, Blood |
| C.UTF-8 | 1 | awk-csv-group | Blood |
| C.UTF-8 | 1 | awk-count-key | Blood |
| C.UTF-8 | 1 | awk-log-stats | Blood |
| C.UTF-8 | 1 | fd-default | Blood |
| C.UTF-8 | 1 | fd-unrestricted | Blood |
| C.UTF-8 | 1 | fd-extension | Blood |
| C.UTF-8 | 1 | fd-symlinks | Fire, Blood |
| C.UTF-8 | 1 | fd-regex | Blood |
| C.UTF-8 | 1 | fd-glob | Fire, Blood |
| C.UTF-8 | 1 | fd-type-depth | Blood |
| C.UTF-8 | 4 | grep-tree-list | Fire, Blood |
| C.UTF-8 | 4 | grep-tree-lines | Fire, Blood |

Fire led on all 44 comparable file workloads per locale. Twelve others per locale failed the reference check.

### Linux x64

For single-worker grep, Blood led on nine of 12 questions in each locale. Fire’s aggregate lead depends heavily on `grep-only-matching`, which scored 7.36× in C and 7.00× in UTF-8.

| Locale | Tool | Workers | Fire matched | Blood matched | Fire wins | Ratio | Omit one round |
|---|---|---:|---:|---:|---:|---:|---:|
| C | fawk | 1 | 11/11 | 8/11 | 6/8 | 1.3470× | 1.3447–1.3483× |
| C | fjq | 1 | 11/11 | 11/11 | 10/11 | 2.4786× | 2.4712–2.4901× |
| C | fgrep | 1 | 12/12 | 12/12 | 3/12 | 1.1295× | 1.1278–1.1312× |
| C | fdu | 1 | 3/3 | 3/3 | 3/3 | 1.0837× | 1.0821–1.0858× |
| C | ffd | 1 | 5/7 | 0/7 | 0/0 | — | — |
| C | fgrep | 4 | 0/2 | 0/2 | 0/0 | — | — |
| C | fdu | 4 | 3/3 | 3/3 | 3/3 | 1.1119× | 1.1099–1.1140× |
| C | ffd | 4 | 7/7 | 7/7 | 7/7 | 1.3107× | 1.3076–1.3151× |
| C.UTF-8 | fawk | 1 | 11/11 | 8/11 | 6/8 | 1.3695× | 1.3662–1.3735× |
| C.UTF-8 | fjq | 1 | 11/11 | 11/11 | 10/11 | 2.5188× | 2.5151–2.5208× |
| C.UTF-8 | fgrep | 1 | 12/12 | 12/12 | 3/12 | 1.1334× | 1.1308–1.1357× |
| C.UTF-8 | fdu | 1 | 3/3 | 3/3 | 3/3 | 1.0869× | 1.0851–1.0886× |
| C.UTF-8 | ffd | 1 | 5/7 | 0/7 | 0/0 | — | — |
| C.UTF-8 | fgrep | 4 | 0/2 | 0/2 | 0/0 | — | — |
| C.UTF-8 | fdu | 4 | 3/3 | 3/3 | 3/3 | 1.1037× | 1.0999–1.1075× |
| C.UTF-8 | ffd | 4 | 7/7 | 7/7 | 7/7 | 1.3296× | 1.3215–1.3366× |

#### Rejected comparisons

| Locale | Workers | Workload | Differed from host |
|---|---:|---|---|
| C | 1 | awk-csv-group | Blood |
| C | 1 | awk-count-key | Blood |
| C | 1 | awk-log-stats | Blood |
| C | 1 | fd-default | Blood |
| C | 1 | fd-unrestricted | Blood |
| C | 1 | fd-extension | Blood |
| C | 1 | fd-symlinks | Fire, Blood |
| C | 1 | fd-regex | Blood |
| C | 1 | fd-glob | Fire, Blood |
| C | 1 | fd-type-depth | Blood |
| C | 4 | grep-tree-list | Fire, Blood |
| C | 4 | grep-tree-lines | Fire, Blood |
| C.UTF-8 | 1 | awk-csv-group | Blood |
| C.UTF-8 | 1 | awk-count-key | Blood |
| C.UTF-8 | 1 | awk-log-stats | Blood |
| C.UTF-8 | 1 | fd-default | Blood |
| C.UTF-8 | 1 | fd-unrestricted | Blood |
| C.UTF-8 | 1 | fd-extension | Blood |
| C.UTF-8 | 1 | fd-symlinks | Fire, Blood |
| C.UTF-8 | 1 | fd-regex | Blood |
| C.UTF-8 | 1 | fd-glob | Fire, Blood |
| C.UTF-8 | 1 | fd-type-depth | Blood |
| C.UTF-8 | 4 | grep-tree-list | Fire, Blood |
| C.UTF-8 | 4 | grep-tree-lines | Fire, Blood |

#### Slower or tied

| Locale | Workers | Workload | Ratio |
|---|---:|---|---|
| C | 1 | awk-csv-sum | 0.9784× |
| C | 1 | awk-literal-filter | 0.8074× |
| C | 1 | jq-identity-compact | 0.9408× |
| C | 1 | grep-common-count | 0.9074× |
| C | 1 | grep-common-lines | 0.9579× |
| C | 1 | grep-rare | 0.9083× |
| C | 1 | grep-ignore-case | 0.8985× |
| C | 1 | grep-word | 0.9001× |
| C | 1 | grep-alternation | 0.8988× |
| C | 1 | grep-regex | 0.9904× |
| C | 1 | grep-regex-noliteral | 0.8913× |
| C | 1 | grep-invert | 0.7291× |
| C.UTF-8 | 1 | awk-csv-sum | 0.9791× |
| C.UTF-8 | 1 | awk-literal-filter | 0.7966× |
| C.UTF-8 | 1 | jq-identity-compact | 0.9422× |
| C.UTF-8 | 1 | grep-common-count | 0.9238× |
| C.UTF-8 | 1 | grep-common-lines | 0.9642× |
| C.UTF-8 | 1 | grep-rare | 0.9194× |
| C.UTF-8 | 1 | grep-ignore-case | 0.9197× |
| C.UTF-8 | 1 | grep-word | 0.9157× |
| C.UTF-8 | 1 | grep-alternation | 0.9104× |
| C.UTF-8 | 1 | grep-regex | 0.9897× |
| C.UTF-8 | 1 | grep-regex-noliteral | 0.8923× |
| C.UTF-8 | 1 | grep-invert | 0.7266× |

## Compiler kernels on the same Mac

All 20 [hbench kernels](../bench/hbench/) returned the same `RESULT=` line as C before timing. Each implementation ran one warmup and five fresh timed processes. The table gives median wall time in milliseconds and median CPU time in parentheses for threaded programs. Here **Fire time divided by C time** means lower favors Fire.

| Kernel | fire | c | Fire / C |
|---|---:|---:|---:|
| 01_sieve | 116.98 | 95.52 | 1.225x |
| 02_nbody | 1690.25 | 776.38 | 2.177x |
| 03_matmul | 26.32 | 26.06 | 1.010x |
| 04_mandelbrot | 1266.23 | 1170.93 | 1.081x |
| 05_quicksort | 132.01 | 114.09 | 1.157x |
| 06_sha256 | 745.07 | 395.75 | 1.883x |
| 07_hashmap | 201.85 | 137.72 | 1.466x |
| 08_binary_trees | 101.67 | 277.95 | 0.366x |
| 09_json_parse | 32.95 | 16.98 | 1.940x |
| 10_dijkstra | 150.53 | 95.12 | 1.582x |
| 11_fft | 103.62 | 90.93 | 1.140x |
| 12_raytrace | 30.93 | 17.50 | 1.767x |
| 13_lz77 | 53.19 | 46.79 | 1.137x |
| 14_blake3 | 667.64 | 149.80 | 4.457x |
| 15_regex_nfa | 555.43 | 397.78 | 1.396x |
| 16_mt_mandelbrot | 563.87 (8220.00) | 434.28 (6230.00) | 1.298x |
| 17_mt_matmul | 47.78 (600.00) | 29.10 (260.00) | 1.642x |
| 18_mt_raytrace | 325.40 (4760.00) | 84.15 (1130.00) | 3.867x |
| 19_mt_blake3 | 196.03 (2250.00) | 44.26 (490.00) | 4.429x |
| 20_mt_binary_trees | 17.62 (140.00) | 129.26 (1690.00) | 0.136x |

The geometric mean for 01–19 was **1.572× C time**. Fire reuses nodes in 08 and 20. We excluded 20 from the mean because C allocates each node separately. For threaded kernels, C launches 16 workers and Fire uses up to 16 adaptively. Fire also parallelizes initialization in 17.

## Weather aggregation

We ran the [1brc program](../bench/1brc/) on **3,746,704 distinct daily observations**, a smaller trial than one billion rows. The data covers 5,646 US stations in 2023–24, with one quality-cleared maximum per station and date. The 123,138,074-byte input preserves tenths of a degree Celsius. Fire matched the integer reference byte for byte. This standalone test reports wall time in milliseconds and CPU time in parentheses with adaptive scheduling.

| Run | Wall time (CPU time), ms |
|---|---:|
| Fire standalone | 28.13 (173.45) |

Sources for the aggregation

- Menne, Matthew J., Imke Durre, Bryant Korzeniewski, Shelley McNeill, Kristy Thomas, Xungang Yin, Steven Anthony, Ron Ray, Russell S. Vose, Byron E. Gleason and Tamara G. Houston (2012). [Global Historical Climatology Network – Daily, Version 3](https://doi.org/10.7289/V5D21VHZ). NOAA National Climatic Data Center. GHCN-Daily 3.35, U.S. USC and USW subset, TMAX, 2023–2024, accessed 2026-12-25 UTC.
- Menne, M. J., I. Durre, R. S. Vose, B. E. Gleason and T. G. Houston (2012). [An Overview of the Global Historical Climatology Network-Daily Database](https://doi.org/10.1175/JTECH-D-11-00103.1). Journal of Atmospheric and Oceanic Technology, 29, 897–910.

The [kernel and weather samples](evidence/0.0.3.13/kernels.json) include wall and CPU times for each run. The [kernel disclosure](evidence/0.0.3.13/kernel-symbols.txt) includes proof status and linked symbols for the Fire binaries.

## Programming experiments

On the authors' tasks, agents got 32 of 48 first attempts right in [round 3](../bench/crucible/results/2026-12-round-3/README.md) and 42 of 48 in [round 4](../bench/crucible/results/2026-12-round-4/README.md). The latter used a prototype with automatic runtime checks. The released compiler keeps strict defaults. The experiment did not independently isolate the effect of the language change.
