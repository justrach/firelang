# Finding faster resident builds

On macOS or Linux, start from a full checkout with the matching compiler
built by `sh bootstrap/build.sh --seed`. Run on an otherwise quiet machine.
Use a new directory for each search. No external Python packages are needed.

```sh
python3 -Bu bench/tune_resident.py --keep --output .fire-build/search-1
```

Open `.fire-build/search-1/index.html` locally. Select a cell to see its
winner, or a table row to see what changed from the parent. Positive
percentages mean less time. The table can be sorted by startup, light edits,
heavy edits and worst edit. Reported startup includes building a private host
and linking the first program. The worker limit describes potential parallelism.
The experiment does not measure energy or total CPU consumption.

Omit `--keep` for a report only. With `--keep` a successful run saves a
machine-local profile in `.fire-build/resident-profile` for subsequent
`--watch` and `--resident` sessions in this checkout. Normal builds keep their
existing behavior. Stop active sessions before changing profiles. Remove
the profile to return to the stock setting. Changes to the compiler,
resident inputs, solver or machine invalidate the profile. No generated
code, flags or paths are read from the profile. Each choice selects from
the trusted implementations in this tree. An explicit `FIRE_JOBS` overrides
the selected worker limit.

## How the search works

The design adapts [MAP-Elites](https://arxiv.org/abs/1504.04909). A single
leaderboard can discard a useful low-concurrency setting early. This search
keeps the best candidate in each occupied cell, then samples parents
across cells. Each child changes one setting. Parents run again in their
children's batch, and the report shows those paired differences. A single
development observation is noisy and cannot establish a causal effect.

* Rows group proof worker limits into 1–4, 5–8 and 9–16. Auto uses the
  compiler's CPU limit on these large inputs. The compiler can use fewer
  workers or stay serial.
* Columns separate policies that favor lighter edits, favor heavier edits
  or perform similarly on both. Within each project the lower half of the
  edits by proof cache misses, rounded down, are light. A speed ratio must
  exceed the other group's by more than 3% to count as a preference.
* Cell quality is the geometric mean of the two projects' speedups over
  the paired incumbent, using total time per project. The search draws
  from every occupied cell before revisiting one in that generation.
  Warmup is excluded from quality and promotion.
* The default first generation spans worker counts, launch thresholds and
  text processing. Two further generations each try four unseen mutations.
  `--children`, `--generations` and `--seed` control the budget and random
  choices. The archive is local to one experiment so stale measurements
  cannot defeat new candidates. A saved winner is the next incumbent.

Each name describes a combination of settings. `j8` caps proof workers at
eight. `m16` starts workers once the existing counter of recent misses,
decremented on hits, reaches 16 at a declaration boundary. The ordinary
threshold is 64. Earlier startup may parallelize a burst of new proofs,
but workers can spend time walking declarations already in cache.
`emit` batches decimal writes to the SMT buffer and handles one-byte strings
directly. `scan` skips spans with no relevant delimiter while looking for
unused solver definitions and blanks the same definitions. These changes
must preserve emitted text, name boundaries and the unsigned decimal
representation. Proof budgets, obligations, worker result checks and the
main solver's final authority are unchanged.

## What earns a local update

The development inputs are real edits to `fdu` and `ffd`. The best eligible
cell supplies one challenger. Validation uses different files, `fgrep`
and `fawk`, five edits each, with three independent sessions per file by
default. Inputs are pinned at `c8ec1a52`. The default `--skip 6` holds back
the latest six versions per validation file for the ordinary CI comparison.
For another independent experiment, choose a new block of history before
testing, for example `--skip 12`. Do not use validation results to tune the
search. Each timed compiler sees each source revision once per replay.

* Every linked executable, including the warmup, must match a fresh
  nonincremental build byte for byte. Fresh builds can reuse runtime
  objects. All resident modes must agree on proof, function and front-end
  counts. Each session must reject a wrong function body and preserve the
  last valid executable.
* The challenger must win on total development time. Validation sums
  per-edit medians. It requires at least 3% lower total time, no project
  regression over 1%, and wins on a majority of edits and rounds.
  The median fractional saving across rounds must exceed twice its median
  absolute deviation. This heuristic filters noisy runs.
* Before promotion the active profile in a private checkout must pass
  differential tests including mutated contracts, dependency changes
  and Linux x64, macOS ARM64 and Windows x64 objects. The local profile
  is replaced atomically only if the incumbent and fingerprint still match.
  Timings only characterize the tested edits. Other projects may regress.

`samples.jsonl` records hashes, wall times, order, counters and mutation
checks. `archive.json` records each parent, measured behavior and final
cell membership. `decision.json` records the validation result when a
challenger ran. A run that aborts before validation leaves no new profile.

## Separate self-build experiment

```sh
python3 -Bu bench/tune_self.py --output .fire-build/self-1.json
```

This development probe varies ten existing inlining budgets in temporary
compilers. It checks identical stage 2 and 3 objects for each policy, then
builds the unchanged compiler source with that policy. The resulting
executable must reproduce the stock compiler object and checked example
objects. Timing covers emission of the original compiler object with
`--system`, excluding linking. This probe never installs a compiler and
does not contribute to the real-edit decision.
