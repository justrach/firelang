# Crucible

Crucible asks one question: **when a model writes a program in this language, how often is the result right, and how often is it wrong without anyone being told?** It also measures the speed, build time and size of the programs.

The 16 tasks were written for this benchmark. Each is a stdin to stdout program with an exact byte-for-byte answer and a specification of one page. Ordinary tests miss the likely mistakes on purpose: joins between read chunks, sums above 2^64, equal timestamps, wrapped intervals, empty groups, races.

Languages: Fire, Rust, Zig and Go, and since round 2 [Blood](https://github.com/anomalyco/blood). Rattle compiles Rust, so it gets the contest's Rust programs and is compared with `rustc`.

## Results

[Round 1](results/2026-12/README.md) established the baseline. [Round 2](results/2026-12-round-2/README.md) added Blood and followed changes prompted by the first round. The next two rounds used the same 16 tasks across three model sizes.

| Fire version | First attempts correct | Result-changing mutations that went undetected |
| --- | ---: | ---: |
| [Round 3 with statements](results/2026-12-round-3/README.md) | 32 of 48 | 101 of 143 |
| [Round 4 with automatic runtime checks](results/2026-12-round-4/README.md) | 42 of 48 | 96 of 144 |

The Fire authors knew the tasks while developing the language. Round 4 used an experimental compiler. The released language continues to require proofs by default. These rounds cannot isolate the effect of any one change.

## Rules, fixed before the first measurement

This section was committed before any model was run or any language was scored. Later changes are listed at the end with the reason.

1. **Specifications do not name a language**, and no task was picked or dropped for how a language does on it. A task is removed only if its reference is shown to be wrong, and then for all languages.
2. **Tasks are validated without the author.** A second agent sees only `spec.md` and writes its own solution. It must agree with `ref.py` on all generated cases. Each of the 8 mutants in `mutants.json`, a plausible mistake, must fail at least one hidden case.
3. **Hidden cases use a new random seed** drawn at grading time, after all submissions exist. The report records it.
4. **No output normalization.** Exit status 0 and identical bytes, or the case fails.
5. **Release builds** as each project documents them: `fire build --release`, `rustc -C opt-level=3` (edition 2024), `zig build-exe -O ReleaseFast`, `go build`, `blood build --release`. Rattle's compiler has to build itself first; without a checked build of all its proofs that is `--unproved`, so its theorems do not cover the programs measured here. The seeded-bug track also builds Rust with `overflow-checks=on` and Zig with `ReleaseSafe`, because those are the settings a careful user would pick there.
6. **Every result is published**, including the ones Fire loses. There is no combined score. A combined score needs weights, and whoever picks the weights picks the winner.

## Track A: models

A contestant is one model with one language. It gets the specifications, the documentation that ships with the toolchain, and one tool, `attempt.py`, which builds a program and runs it on the examples from the specification. It is told to stop when it believes that the program is right for every valid input. It does not see hidden cases, `ref.py`, `gen.py` or `mutants.json`. Run folders are outside the repository, and transcripts are searched for reads of those files. A run that read them is void.

The numbers come from the log of `attempt.py` and from grading, not from what the model says:

| Metric | Definition |
|---|---|
| **solved** | final program passes every hidden case and the large case in time |
| **first try** | the first program sent to `attempt.py` is already solved |
| **escaped** | final program builds and passes the examples, but fails a hidden case: wrong, and nothing said so |
| **caught** | final program does not build, or fails an example: wrong, and the model knows |
| **attempts** | calls of `attempt.py` for a task (median) |

*Escaped* is the number to look at for generated code. *Solved* is reported next to it, because a language could avoid escapes by rejecting everything.

Each figure has a 95% Wilson interval. Differences inside the intervals are called differences inside the intervals.

## Track B: planted bugs

`mutate.py` takes programs that pass every hidden case, all by the same model, and puts one mistake at a time into them: a limit that is off by one, a negated condition, a wrong sign, a number that is one too large or small, or the wrong one of two names. The rules for the edits are the same in every language and the place is random, so nobody chooses places that suit a language. Then the program is built and runs the hidden cases. For each edit we record who notices: the compiler, the program when it runs (it stops with an error), or nobody (wrong output and exit status 0). Edits that change no result are counted separately. The unedited program is the control: it has to build and pass.

Rust and Zig are built twice, with the fast settings of the contest and with the checks a careful user would keep (`overflow-checks=on`, `ReleaseSafe`). Fire programs have the contracts that their author wrote to get them through the checker, and no others.

Rejecting a program is only worth something if the mistake matters. A rejected program cannot run, so for those edits nobody can tell. The number to compare is therefore how many edits end in **silent** wrong output.

## Track C: speed, build time and size

- `perf` cases of the tasks, using programs that solved the task in every compared language and came from the same model with the same instructions. Languages are interleaved, 1 warmup and 5 timed runs, median.
- [hbench](https://github.com/hlangdev/hbench) kernels, which are not ours, under that project's protocol.
- Build time and size of the contest programs.

These are separate tables. Tasks from [gungnir](https://github.com/GustavoWidman/gungnir) were planned as a third source and have not been run. Timings are from a shared virtual machine, so differences under 5% mean nothing.

## Not claimed

Crucible is not the first multi-language benchmark for generated code (gungnir predates it), 16 tasks are few, all authors here are models, and the makers of this benchmark also work on Fire. Fire was changed while the tasks were being written, by the same people. Those changes (loop contracts, promises of opaque calls, error positions, `byteSlice`, a complete stdin example, code generation) came from an audit of Fire and from hbench, not from attempts at these tasks. Nobody improved the other languages or their documentation for this occasion. The compiler is frozen before the first model runs, and its commit is in the report.

A proof in Fire covers the contract that was written, not the specification in `spec.md`.

## Running it

```sh
python3 bench/crucible/validate.py                  # references against mutants
python3 bench/crucible/grade.py SUBMISSIONS --json report.json
python3 bench/crucible/mutate.py SUBMISSIONS --seed N --json mistakes.json   # track B
python3 bench/crucible/checked.py SUBMISSIONS --seed N --json checked.json   # time with and without checks
python3 bench/crucible/builds.py SUBMISSIONS --json builds.json              # build time and size
```

`SUBMISSIONS/LANG/TASK.EXT` holds the programs. `attempt.py` is the contestant's tool; it needs a `run.json` with `lang` and `tasks` in the run folder. `report.py` prints the tables of a results folder.

## Changes after the first measurement

- Track B was described as mistakes placed by hand, with a second set of Fire programs that have contracts for the property. That was replaced by random edits after track A and before the first measurement of track B. Placing by hand leaves the choice of the place to the makers of Fire. The tool had been tried on one task (`exact-total`, seed 1, two edits of each kind). After that trial one thing was changed: the `b` in front of Rust's byte strings is no longer taken for a name.
- Round 2 has the tasks, the prompt, the generators and `attempt.py` of round 1. Blood was added to the list of languages, and `checked.py` and `builds.py` are new. The seed of the hidden cases is new; the seed of track B is that of round 1, so that the edits of Rust, Zig and Go need not be run again.
