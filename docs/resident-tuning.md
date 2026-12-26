# Finding faster resident builds

On macOS or Linux, start from a full checkout with the matching compiler
built by `sh bootstrap/build.sh --seed`. Run on an otherwise quiet machine.
Use a new directory for each search. No external Python packages are needed.

```sh
python3 -Bu bench/tune_resident.py --keep --output .fire-build/search-1
```

For a focused comparison, repeat `--candidate` to choose the starting
settings. The incumbent is included automatically. A single generation
compares those choices without adding mutations. This example checks two
independent changes and their combination, then validates only the best
eligible challenger. It leaves the installed profile alone.

```sh
python3 -Bu bench/tune_resident.py --skip 18 --train-edits 4 --rounds 3 \
  --candidate names --candidate span --candidate names-span \
  --generations 1 --output .fire-build/search-2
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
* The default first generation spans worker counts, launch thresholds,
  name lookup, text processing and the resident options below.
  Two further generations each try four unseen mutations.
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

`names` memoizes the compiler's existing service, buffer and I/O name
lookups for one fixed-target build. Each lookup has a separate table. A
match requires the same length and all the same bytes. A collision replaces
an entry. A long name, synthetic token or allocation failure uses the
original lookup. The three tables together use up to 768 KiB per compiler
request and disappear when the compiler child exits. They never cache
user declarations, bindings, diagnostics or proof answers.

`span` copies runs of ordinary bytes while translating a proof query to its
integer form. Every opening parenthesis still takes the existing translation
path. `python3 -B bench/test_proof_text.py` compares the translated bytes and
name lookup results with the original compiler, including changes to
the spelling at a reused source offset.

## Resident options

The following settings apply to `--resident` and `--watch` sessions.
For a runtime option, set the listed environment variable to `1` to try it
or `0` to override the saved setting. Compiler options take effect
when building the private host. Start a new session after changing settings.

| Setting | Environment variable | Benefit and cost |
|---|---|---|
| `solver` | `FIRE_LIVE_SOLVER` | A private process keeps separate integer and bit-vector Z3 contexts. Saves context creation on misses, adds a process and a round trip per local solver call. |
| `proofs` | `FIRE_LIVE_PROOFS` | The first miss takes a snapshot of the checked prefix. Workers construct and solve later groups while the main process handles the current group. Fully cached edits skip worker setup. A late miss may leave too little work to offset the fork. |
| `link` | `FIRE_LIVE_LINK` | macOS executable builds can reuse validated runtime object bytes. An unchanged object can also skip linking if the previous output and dependencies still match. Validation and keeping bytes in memory have a cost. Other hosts use the normal linker. |
| `keys` | `FIRE_LIVE_KEYS` | Reuse canonical proof text up to a matching token boundary while the solver context is unchanged. The dependency walk and full digest still run. Short queries can cost more to compare than to rebuild. |
| `slice` | `FIRE_LIVE_SLICE` | Delay solver definitions and duplicate groups of unobserved constants. Reduces loading time on a proof miss, with indexing overhead and possible changes to solver search order. |
| `share` | `FIRE_LIVE_SHARE` | Reuse completed optional proof and loop-guess answers between workers on a warm edit. Saves duplicate calls at the cost of a shared table and extra probes. |
| `terms` | `FIRE_LIVE_TERMS` | Batch decimal and text writes and reuse completed proof templates in the same edit. A second lookup can cost more for rarely repeated terms. |
| `reparse` | `FIRE_LIVE_REPARSE` | Reuse ordinary declarations after they move, with separate checks for lookahead, declaration visibility and parser state. Requires the front-end overlay, which the profile enables automatically. Exact checks, relocation and allocation tags add work and memory. |
| `quick` | `FIRE_LIVE_QUICK` | Try simplex in private integer proof workers. Inconclusive replies require ordinary retries, which can slow difficult proofs. The main solver and bit-vector fallback retain their usual settings. |
| `fastlink` | `FIRE_LIVE_FASTLINK` | Enables the macOS link plan and an extra initial native link to validate a smaller libSystem interface. Changed imports can force a full SDK link. |
| `batch` | `FIRE_LIVE_BATCH` | With `proofs` and at least two workers, distribute uncached integer questions within a declaration on warm edits. This can shorten a long proof but starting workers on the first miss can slow small edits. |
| `bind` | `FIRE_LIVE_BIND` | With `fastlink`, permit changes to imports satisfied by strong definitions in unchanged runtime objects. This can avoid a full SDK lookup at the cost of checking the provider set. |
| `overlap` | `FIRE_LIVE_OVERLAP` | On a warm macOS link plan, allow linking to private storage while the helper publishes cache entries. Adds a pipe and final confirmation. |
| `ahead` | `FIRE_LIVE_AHEAD` | With `overlap` and a calibrated macOS `fastlink` plan, predict the object after type checking and link it privately during proofs. This spends an extra process and duplicates native code generation. A mismatch discards that work. |
| `queue` | `FIRE_LIVE_QUEUE` | On warm proof batches with three or more workers, use one traversal and a pool of solvers. A long dependency chain can stall that traversal. Quick mode retains the normal scheduler. |
| `witness` | `FIRE_LIVE_WITNESS` | Try to refute optional remainder rewrites with concrete assignments in a private integer context. A failed probe adds work and falls back to the ordinary check. Disabled with quick mode or a remote solver handle. |
| `edges` | `FIRE_LIVE_EDGES` | Index proof dependencies once per request in stable order. Needs temporary space. Unsupported lists and allocation failures retain the original walk. |
| `owner` | `FIRE_LIVE_OWNER` | With `batch`, avoid duplicate satisfiability checks in speculative walks. If the owner fails, the main compiler still checks the requirements. |
| `sites` | `FIRE_LIVE_SITES` | On exact cache misses, look up earlier conclusive answers under a consistent renaming of opaque node labels. Adds a bounded in-memory index and an extra scan on misses. |
| `tokens` | Compiler option | Enable `front` and `arena`, pack disjoint compiler literal comparisons and resolve declaration chains in the current table. This can reduce lookup time at the cost of a larger compiler. |
| `front` | Compiler option | Scan ordinary tokens in batches and check spelling and scope in the current arena. Complex tokens still use the ordinary lexer. |
| `arena` | Compiler option | Inline simple compiler arena operations. Retain bounds checks for variable indexes. The extra compiler code may increase startup time and memory usage. |

The first query in each logic per edit must begin with the compiler's
`(reset)`. A disconnected solver fails the request and the next request
can start a new process. Workers create local contexts. They cannot publish
results to the next edit. The main compiler checks the prefix, command,
mode and budget before consuming a worker result.

With `proofs` and `batch`, a hit in the inherited table before
the first miss enables finer scheduling.
In that case, workers start on the first miss, even below the usual
declaration threshold. An edit without early reuse keeps that threshold. A request
satisfied entirely by caches still skips worker creation. On the warm path,
each worker counts integer questions absent from the inherited table.
The first 32 groups take one question apiece. The width doubles every 32
groups. Group 256 takes question 8,033 and the rest. Each group
takes one claim byte, numbered from zero. A waiting process consumes
the optional first byte before dispatch. Even with that wakeup, all
257 bytes fit in an empty 512-byte pipe. This lets the parent finish
dispatch and drain replies even when the reply pipe is full. Workers
still send 16-byte records and the parent checks each actual proof.
A bit-vector fallback stays with its group. The main process solves a
bit-vector miss before group one locally. Set `FIRE_LIVE_BATCH_STATS=1`
to see whether the path ran, how many groups the main compiler reached,
and how many missing answers it obtained from workers.

The `slice` option keeps all pinned commands, the current query and its
transitive dependencies. For otherwise unused constants with identical
declarations and unary facts, at least one witness remains in the solver.
For example, each distinct literal length still has a witness. A later
reference loads the original constant and all its facts before use. Values
never become aliases in a query. An unsupported prefix or new global
assertion causes a reset and full replay. This setting has its own proof
cache identity. Resource budgets and acceptance criteria stay the same.

On macOS the first eligible link records the system linker command,
runtime bytes, toolchain, SDK, dependencies and missing paths. The driver
checks its Mach-O import reader against the system symbol listing. On a
changed object it recomputes the runtime selection. If it still matches,
the native linker can run directly. A changed toolchain, new runtime set
or unfamiliar format triggers ordinary discovery. For unchanged objects
the driver also checks the executable contents before skipping the link.
A failed build preserves the previous executable.

With `fastlink`, an eligible canonical executable supplies the target,
versions and ordinary strong imports of the sole libSystem dependency.
The driver builds a private text stub and requires a byte-identical probe
from the same native linker. It checks the toolchain, dependency set,
runtime objects and resulting bindings on reuse. By default it requires
exactly the same imports. With `bind`, a changed import must resolve inside
the same strong runtime provider set. The only external definition of the
Fire object must be `_main`. The provisional image must reproduce the provider
set and library interface. Unsupported cases use the regular SDK path.

With `overlap`, the compiler must have finished all proofs and emitted a
complete object before private linking can start. The driver waits for a
second message confirming successful helper exit and acceptance of the
snapshots. Without it the session stops and leaves the old executable
intact. Source, link inputs and output are checked before publication.
A missing notification pipe, first link, check-only request, library build
or `FIRE_CACHE_VERIFY=1` takes the ordinary sequential path.
`FIRE_LIVE_OVERLAP_STATS=1` reports confirmed provisional objects.

With `ahead`, an isolated compiler child can try a private native link
before the real compiler finishes its proofs. The child cannot send
proof answers or update shared snapshots. It has one second to produce
a prediction. The compact linker has 250 ms for the speculative attempt.
Only a complete prediction can start that link. An unavailable prediction,
unsupported import, timeout or mismatch falls back to the checked object.

The main compiler still constructs the proofs and generates its own object.
The driver compares the whole object, validates the plan, checks the
private executable again after confirmation and requires the usual input
and output checks. Verification mode, first builds, libraries, non-macOS
drivers and check-only requests do not request predictions.
`FIRE_LIVE_AHEAD_STATS=1` reports private links and exact matches. Run
`python3 -B bench/check_live_ahead.py` for protocol and fallback tests.

`FIRE_LIVE_SITE_STATS=1` separately reports exact cache misses resolved by
the site index. The ordinary counters still describe exact lookups. See
[proof reuse](proof-cache.md) for the key and its invalidation rules.

To inspect the new options, set `FIRE_LIVE_SHARE_STATS`, `FIRE_LIVE_TERM_STATS`,
`FIRE_LIVE_REPARSE_STATS` or `FIRE_LIVE_FASTLINK_STATS` to `1`. These report
worker solver calls, local template reuse, replayed declarations and linker
decisions respectively. The ordinary front counters retain their previous
meaning so that runs with the same source edits remain comparable.

Set `FIRE_LIVE_SOLVER_STATS`, `FIRE_LIVE_PROOF_STATS`, `FIRE_LIVE_LINK_STATS`
or `FIRE_LIVE_SLICE_STATS` to `1` to see context creation and reuse, accepted
worker answers, full links, relinks or reuse, or solver prefix byte counts.
The tuner clears these switches and keeps the last executable in place
between edits in every resident session. The following example compares all combinations of the three original
runtime switches against a saved `names` profile on macOS.

```sh
python3 -Bu bench/tune_resident.py --skip 24 --generations 1 \
  --candidate names-solver --candidate names-proofs --candidate names-link \
  --candidate names-solver-proofs --candidate names-solver-link \
  --candidate names-proofs-link --candidate names-solver-proofs-link \
  --output .fire-build/search-3
```

A focused screen for the newer settings can compare
`names-link-keys-front-arena`, `names-link-keys-slice-front-arena` and
`names-proofs-link-keys-slice-front-arena`. Leave `link` out on Linux.
Use a fresh validation block for each new experiment. The original replay
at `--skip 24` and the follow-ups at `--skip 30`, `36`, `42`, `48`, `54` and `60` are for reproduction only.

To measure a compiler change, pass `--baseline PATH` to use a frozen
checkout for the incumbent. Both trees must have the same native compiler
and the same active profile name, each validated against its own sources.
The tuner records both fingerprints and checks the previous checkout
again before promotion. This keeps overhead added to the new code from
inflating the measured win. The ordinary fresh build uses the current tree.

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
challenger completed validation. The installed profile survives an
interrupted replay.

When cache counts differ or a linked executable differs from the fresh
build, the tuner stops. If it can write the report, `rejection.json`
identifies the revision, run order, counters and executable hashes for
the rejected comparison. It records both kinds of disagreement even when
the first check fails. This revision contributes no timing sample. Use
the hashes to distinguish a changed executable from different amounts of
proof work. A matching hash alone cannot qualify the setting.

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

## Experimental proof work

The queue uses one worker to walk the remaining declarations while the
others solve separate questions. The worker count includes the traversal.
The main compiler still constructs and checks each obligation in source
order. Each queued question carries the complete scope, logic, solver
budget and the length of its immutable prefix. The main compiler verifies
every byte of new context before reusing a matching reply. A bit-vector
reply attached to a failed integer query requires the same scope and
context. A failed check, missing row, capacity limit or broken connection
leaves the ordinary solver in charge. The 500 ms wait bound limits only
speculation. It cannot approve or reject a proof. The mapping reserves
8 MiB of prefix space and 16 MiB of scope space for at most 8,192 jobs.
Use `FIRE_LIVE_QUEUE_STATS=1` to see how many jobs were issued and matched.
One job can supply both integer and bit-vector replies.

A witness probe adds equalities to the current integer question with
the same 20,000-unit cap. Only a complete SAT response at stack level
zero can decline the proposed rewrite. A restricted UNSAT result cannot
authorize a rewrite. The original solver sees only the original prefix.
Required checks, division safety and bit-vector queries remain unchanged.

Run `python3 -B bench/check_live_queue.py`, `python3 -B bench/check_live_witness.py`
and `python3 -B bench/check_live_edges.py` to compare the experiments
with fresh compiler results and exercise failures.
