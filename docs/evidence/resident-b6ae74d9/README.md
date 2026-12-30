# Resident compiler checkpoint at b6ae74d9

This is a source and evidence checkpoint for 13 experiments on checked, linked edits. It preserves the resident parent and four variants per experiment. **None of the 52 variants passed both development groups.** The normal compiler, launcher and release settings are unchanged.

Use the [study table](timings/README.md) to identify a variant and the [source changes](changes) to examine it. The [earlier checkpoint](../resident-22727c3d/README.md) has its own baseline. The two checkpoints restore independently.

## Verify without compiling

Use a full Git clone with revision `b6ae74d900223790b77f9e276bbf247271c73459`, Python 3.12 or newer and a POSIX filesystem. From the repository root, run these commands.

```sh
kit=docs/evidence/resident-b6ae74d9
python3 -IB "$kit/restore.py" check
python3 -B "$kit/timings/verify.py"
```

The [restorer](restore.py) reads the [pinned Git files](inputs.json), applies the [resident patch](parent.patch) to a temporary directory, then restores the individual variants. It verifies a SHA-256 manifest of every restored source file against the expected digest for each tree. The [variant list](experiments.json) records the exact settings and manifest digests. The text profiles used to build the compiler are stored as [shared records](profiles/records.jsonl) and [record order](profiles/order.json). These are build inputs. There are no compiled hosts, runtime caches or raw machine profiles in this checkpoint.

The [timing verifier](timings/verify.py) reconstructs the six-round journals byte for byte, checks their hashes and repeats the selection decisions. It covers 9,360 timed requests including starts and 1,950 recovery checks. These were development measurements on one Mac. Timing included verification and publication of the executable. The separate input writes and executable comparisons ran outside the request clock. The resident builds used 16 workers, while fresh builds used automatic worker selection with the application cache disabled.

## Restore one version

Choose new destination directories. These commands only write source kits. Run them from the repository root after setting `kit` as above.

```sh
python3 -IB "$kit/restore.py" parent ../fire-resident-parent
python3 -IB "$kit/restore.py" layout ../fire-layout-m0 --mode m0
```

The second command restores the shared bounds check with numeric addressing. To restore a different variant, change the study name, directory and mode together. Each kit contains its own README and `fire-edit` launcher. Keep each kit separate from the working checkout. Preparing a host requires Apple silicon, a compatible Apple Clang and LLVM profile toolchain, the macOS SDK and the Fire bootstrap dependencies. No toolchain or binary is installed by the restorer.

## Limits

* The recorded source variants are research code. Lean files under the study directories cover specific invariants and counterexamples. They do not verify the complete native compiler, solver, cache implementation or linker.
* The primary layout comparison finished. Work paused after 92 of 100 sessions in a separate consecutive-edit test. That partial run is excluded. The full follow-up validation for layout remains pending.
* These records cover this group of studies only. Private working archives, additional diagnostics, command history and credentials are excluded. The measurements do not establish held-out results or native Linux or Windows performance.
