# Resident compiler development measurements

These are the completed six-round comparisons on an Apple M3 Ultra for compiler revision `b6ae74d9`. Each study compared four settings with fresh builds (`auto`) and the prepared resident compiler (`scope`). None of the 52 settings met every selection condition. This record covers development histories only. Background load varied. Compare settings within a study. These measurements establish neither held-out performance nor native Linux or Windows performance.

## Check the records

Run from this directory with Python 3.12 or newer. The second command prints the full score for a study from the table below.

```sh
python3 -B verify.py
python3 -B verify.py --details layout
```

[Builds](builds.csv) lists checked and linked request times in milliseconds, with the execution order in a separate column. Revision zero is a session start. Revisions one through three are edits. Round numbers start at zero. Each of the five histories uses four real Git revisions. [Common records](records.json) maps history and revision index to the commit prefix, source and executable SHA-256 values and resident cache counters.

Each original journal recorded identical executable hashes for every setting and identical counters for all resident settings at a given revision. After each history, each resident host also produced the same recovery digest following a rejected edit and repair. [The verifier](verify.py) expands these repeated fields in execution order and checks the complete journal bytes against [the original SHA-256 values](studies.json). This verifies the recorded evidence offline. It does not compile or execute the programs.

## How the decision was made

[Scoring](scoring.py) sums per-revision medians across the six rounds. It measures starts separately. The two earlier histories form the replay group and the three newer ones form the routine group. Each candidate had to save over 3% on edits, win a majority of edits and at least five rounds, and show median round savings above twice their median absolute deviation. Starts in aggregate and each project's edit total could regress by at most 5%.

Each condition applies separately to both groups against the resident parent and every required additional reference. In [the study manifest](studies.json), `extra` lists these additional references in candidate order from m0 to m3. Each entry in `unmet` identifies a reference and group where at least one condition failed. During extraction, the scores and every comparison were checked against the original study-specific scoring functions.

| Study | m0 | m1 | m2 | m3 |
|---|---|---|---|---|
| window | Word atomics | Small records | Earlier link | All three |
| deps | Type keys | Order scan | Proof dependencies | All three |
| restart | Proof relay | Deferred fetch | Stop stale hints | All three |
| split | Proof directory | Early staging | Batched replies | All three |
| reuse | Command scan | Buffer sizing | Direct publication | All three |
| prefetch | New arena | Parser and types | Proof records | All three |
| flow | Fire profile | C profile | Both profiles | Four-process profile |
| async | Checker | Writer | Both | Both + remainder |
| slice | Marking | Ownership | Both walks | Both + short names |
| critical | Renew on request | Shared jobs | Both | Both + grouped replies |
| bindings | Job producer | Checker and predictor | All roles | All + status |
| anchor | Before producer | Before pool selection | First question | Proof walk entry |
| layout | Shared check | Inline check | Shared + typed address | Inline + typed address |

The separate consecutive-edit tests, diagnostic traces and follow-ups are outside these six-round comparisons. The layout follow-up was interrupted after 92 of 100 sessions and is excluded.
