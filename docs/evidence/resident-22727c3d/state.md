# Checked Fire edits on an M3 Ultra

**Keep the retained compiler.** On six reserved edits, it delivered checked executables in 273.08 ms, or 22.45× the speed of fresh builds with automatic worker selection. The latest experiment took 335.32 ms. It tried exact machine-word proofs earlier and reused privately generated native code when the checked compiler could validate the input state and function cache replies.

## Held-out comparison

Each time is the sum of per-revision medians across five rounds. The last two columns include the two initial builds. A ratio above 1× means faster than the corresponding fresh build.

| Mode | Six edits (ms) | vs automatic | vs matched | Including first builds (ms) | vs automatic including first builds |
|---|---:|---:|---:|---:|---:|
| Fresh, automatic | 6130.64 | 1.00× | 1.03× | 8266.50 | 1.00× |
| Fresh, eight workers | 6317.89 | 0.97× | 1.00× | 8562.37 | 0.97× |
| Stock resident | 2296.34 | 2.67× | 2.75× | 4829.75 | 1.71× |
| Retained | 273.08 | 22.45× | 23.14× | 2636.55 | 3.14× |
| State, both changes | 335.32 | 18.28× | 18.84× | 2785.88 | 2.97× |

The 50× budget is 122.61 ms for the six edits.

The retained compiler needs a further 55.1% reduction in edit latency to reach that budget. The state experiment lost 1.86% on the reserved ffd changes and 48.06% on fdu. It won 4 of 15 and 1 of 15 paired comparisons respectively. Each history required an improvement above 3% and at least 10 paired wins, among other checks. Both failed. Keep these histories out of future tuning.

To check the effect of a single noisy round, we removed the same round number from both histories and all modes, then recalculated the medians. Across the five omissions the retained compiler reached 22.35× to 23.61× against automatic fresh builds. The state experiment remained 20.57% to 27.74% slower than retained. The decision uses all rounds.

## What the timer measures

Each history starts from an empty application cache. We build one revision followed by three distinct edits. Every fresh build starts a new compiler process. Each resident session keeps the same compiler for one history in one round. Each mode uses its own directory. We rotate the order of modes at each step and reverse it on alternating rounds. The timer includes the first process launch on the first build, then each build request through delivery of the fully checked and linked executable. It excludes preparing compiler binaries and writing the source. The Mac was shared and the operating system could cache files. These measurements cover compilation only.

The stock, retained and state resident hosts all used eight workers. Automatic and matched fresh builds used the same pinned Fire source. All five modes produced byte-identical executables for each revision. All three resident modes returned the same proof and function cache counts. A valid probe and a broken postcondition after each history checked that failures left the prior executable intact. All 30 resident sessions on these two histories passed. This excerpt covers 200 build timings. No native Linux or Windows timing is inferred.

## Check the numbers

In a full Fire clone, run the following command from the repository root.

```sh
python3 -B docs/evidence/resident-22727c3d/verify_state.py
```

The [script](verify_state.py) compares the eight source digests to Git history and checks the recorded order, counts of observations and mutation results. It recomputes the comparison from [individual timings](state-edits.json). This compact record contains the common executable digest and common cache counters after equality checks during measurement. The script cannot recheck binary equality without the original builds.

The [checkpoint guide](README.md) describes how to rebuild either host. In the timing record, `clean` is fresh automatic, `matched` is fresh with eight workers, `default` is stock resident, `control` is retained and `both` is state with the two switches enabled. The extra switches are relative to the [common resident settings](resume.py). The resident host digests are specific to the original Mac toolchain.
