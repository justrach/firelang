# Stream editing with Fire c3d7d2dc

[This build](https://github.com/justrach/firelang/commit/c3d7d2dc4ca5be773420d9ae602a2587876161c4) adds a stream editor in checked Fire. The [reader](../../../examples/tools/pure/fsed.fire) processes complete records in a 128 KiB window. Filters can forward adjacent lines together. A global literal replacement can scan a whole batch when the search string cannot cross a record boundary. Scripts that need the next input or a file operation preserve their execution state while waiting for I/O.

## Compatibility

| Platform | Check | Passed |
| --- | --- | ---: |
| macOS 27 ARM64 | [Apple sed](macos/audit.txt) | 565/565 |
| macOS 15 ARM64 | [Apple sed](macos/apple.log) | 565/565 |
| macOS 15 ARM64 | [xPack GNU sed 4.9](macos/xpack.log) | 650/650 |
| Linux ARM64 | [xPack GNU sed 4.9](linux-arm64/parity.log) | 649/649 |
| Linux x64 | [System sed](https://github.com/justrach/firelang/actions/runs/52443298892/job/162240394726) | 649/649 |
| Windows x64 | [Portable edits and unsupported-operation checks](https://github.com/justrach/firelang/actions/runs/52443298892/job/162240394752) | 13/13 |

The Windows tests require in-place editing and shell execution to return an error and preserve input files. The x64 checks ran on GitHub Actions. The [compatibility guide](../../../examples/tools/fsed.md#compatibility-limits) covers known differences including ambiguous regex captures.

## Single-worker Linux ARM64 observation

The Linux guest measured a lower median for Fire on **five of seven** scripts. The geometric mean of the seven reference-to-Fire ratios was **1.19×**. The largest gain came from rearranging fields. Literal replacement was the slowest case relative to GNU sed. The small differences for branching and joining lines are inconclusive.

These are **exploratory VM results**. The Debian 12 guest had four virtual CPUs and read the inputs from tmpfs. It passed the [guest idle checks](linux-arm64/idle.jsonl), but the [Apple M3 Ultra host](linux-arm64/host-idle.jsonl) had a median of 62% idle CPU and a minimum of 39% over the session. Host contention limits the precision of this comparison. It cannot establish native macOS performance.

Times are median milliseconds. The last column divides xPack GNU sed 4.9 time by Fire time. Above 1× favors Fire.

| Script | fsed | xPack | Ratio |
| --- | ---: | ---: | ---: |
| Literal replacement | 107.04 | 70.34 | 0.66× |
| Select a range | 46.89 | 56.10 | 1.20× |
| Delete matching lines | 69.05 | 81.40 | 1.18× |
| Reorder CSV fields | 161.86 | 350.27 | 2.16× |
| Translate characters | 5.26 | 9.36 | 1.78× |
| Hold space and branch | 137.51 | 138.70 | 1.01× |
| Join lines | 18.81 | 18.06 | 0.96× |

[Raw samples and output hashes](linux-arm64/held.json) cover two warmups and six measured rounds with fresh processes, the C locale and one worker per tool. The [normalized harness](../../../bench/dropin/bench_normalized.py) used a different [held-out public file](linux-arm64/INPUTS.sha256) for each script. All seven scripts matched stdout and exit status.

Both [hosted macOS attempts](https://github.com/justrach/firelang/actions/runs/52443298892) passed conformance and stopped before timing. No window reached 90% minimum and 95% median CPU idle in the [first](macos/idle-1.jsonl) or [second](macos/idle-2.jsonl) set of ten windows.

## Build and trust records

* Linux ARM64 has [source and compiler hashes](linux-arm64/host-inputs.sha256), [axioms](linux-arm64/fsed.axioms), [nm output](linux-arm64/bin.nm) and [readelf output](linux-arm64/bin.dynamic). The release binary is stripped. The [object imports](linux-arm64/release.main.o.nm) and [unstripped link](linux-arm64/release.unstripped.nm) provide symbol detail. The [text section hashes](linux-arm64/build.sha256) agree with and without stripping.
* The local macOS build has [hashes](macos/sha256.txt), [axioms](macos/fsed.axioms), [symbols](macos/fsed.nm) and [linked libraries](macos/fsed.libraries). The [hosted build](macos/hosted-sha256.txt) used the same source.
* The compiler checks Fire code. The standard OS shims and programs invoked through the process API remain outside that proof boundary.
