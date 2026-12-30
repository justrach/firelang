# Fire on Apple Silicon · e058ac85

[Changes on main](https://github.com/justrach/firelang/compare/a6f9c63c173ee90d730e325ae35d1f10ee2c0f08...e058ac854a76c1a3e5cf110a5927000f53892047) · [Mac comparison](https://github.com/justrach/firelang/actions/runs/52690570762) · [Stream editor checks](https://github.com/justrach/firelang/actions/runs/52690578566)

## What changed

* [ffd](https://github.com/justrach/firelang/commit/e058ac854a76c1a3e5cf110a5927000f53892047) can keep using APFS directory counts when one lookup saves one descent. After a larger saving, it can try one extra lookup that finds no empty children. Two consecutive misses stop lookups. The original listing determines which names to print.
* [fgrep](https://github.com/justrach/firelang/commit/7b6ec35c082a4b50f019777a9f649c40cd758b5a) copies confirmed fixed-string matches directly from the input for `-F -o`, preserving spelling with `-i`. This adapts [Blood’s literal matching approach](https://github.com/anomalyco/blood/blob/5724a54d76cceb309858419f24739f604f5f4a21/apps/bgrep/search/literal.blood#L692-L703). GNU-style searches with a single NUL-containing pattern now handle record boundaries and resume seekable input after a result limit.
* [fsed](https://github.com/justrach/firelang/commit/c16f65dd2ccd50d63447275b2e314a17aff3827e) handles more GNU backreferences in repeated, optional capture groups. In the 7,337-case development suite, differences dropped from 414 to 350. Another 50,688-line test still has 9,434 differences. Some nested and ambiguous patterns remain incompatible.

The programs use checked Fire with the 0.0.3.15 compiler and the existing OS runtime. This change adds no compiler or Metal optimizations. Runtime imports are outside the Fire proofs.

## Verification

| Check | Result |
| --- | --- |
| Mac audit | 121/121 including 80 Lean files |
| Native tool builds | Six programs for seven targets |
| Four-worker directory cases and other `ffd` checks | 6,089/6,089 macOS and 6,246/6,246 Linux ARM64 |
| `fgrep` | 34,487/34,487 macOS and 45,575/45,575 Linux ARM64 |
| `fsed` vs xPack GNU sed 4.9 | 799/799 macOS and 798/798 Linux ARM64 |
| `fsed` vs Apple sed | 576/576 macOS |

The platform suites have different coverage. Linux skipped mount tests. The Linux `fgrep` development tests still found differences on pattern files with multiple patterns and NUL bytes. Windows rejects in-place edits and shell commands.

## Stream editor workflow

The [workflow](https://github.com/justrach/firelang/actions/runs/52690578566) built the Linux and Windows x64 executables on macOS. The guest hashes matched the build manifest. Both guests passed 13 smoke tests. Linux also passed 798 differential tests. The Mac passed 799 xPack GNU and 576 Apple checks. We used GitHub Actions for these guests.

[Build hashes](fsed/sha256.txt) · [Guest checks](fsed/guests.txt) · [Runtime imports](fsed/fsed.axioms) · [Linked symbols](fsed/fsed.nm)
