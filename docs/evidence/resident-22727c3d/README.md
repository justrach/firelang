# Resident compiler checkpoint

Use **retained** to continue work on checked edit latency. **foreground** combines two proof experiments. None of the new strategies consistently beat the retained compiler on historical edits. These sources are for development. They leave the installed compiler and its saved profile unchanged.

## Start a session

From the root of a full Fire clone on Apple silicon, use the usual Fire bootstrap dependencies, Python 3.12+, Git with worktree support and Clang with LLVM IR input support. Choose a new directory for the restored source.

```sh
kit=docs/evidence/resident-22727c3d
tree=../fire-retained
python3 -B "$kit/resume.py" restore retained "$tree"
(cd "$tree" && sh bootstrap/build.sh --seed)
python3 -B "$kit/resume.py" run "$tree" "$tree/examples/tools/pure/fdu.fire" -o "$tree/.fire-build/fdu"
```

Type `build` and press Enter to compile. Edit the source in the restored tree, then send another `build` line. End the session with EOF. For a single build, pipe `printf 'build\n'` to the last command. Each launch prepares a private eight-worker resident host with the recorded profile and an empty application cache. Restart it after editing compiler sources.

The [restore helper](resume.py) creates a separate detached worktree at `22727c3dd50134655dec1628b52d12466f3d4ee4`. It checks the full Git tree ID after each patch and leaves the sources editable and unstaged. New files appear as untracked. Preserve any changes before removing the worktree.

## Choose an experiment

Use the first column as the argument after `restore`. Add the corresponding `--mode` to `run`. The default mode is `off` in each tree.

| Source | Modes | What changes |
|---|---|---|
| [retained](retained.patch) | `off` | The experimental baseline. Generates LLVM IR for the resident compiler host, queues proof work, reuses verified results and overlaps linking with checking. |
| [relations](relations.patch) | `off`, `beta`, `bounds`, `relations` | Adds bounded expansion of generated definitions and stronger interval bounds. The last mode enables both. |
| [order](order.patch) | `off`, `word`, `short`, `order` | Tries selected machine-word checks earlier and shortens solver preloads. The last mode enables both. |
| [foreground](foreground.patch) | `off`, `word`, `relations`, `foreground` | Tries the plain integer check before expanding calls and skips early word attempts where they cannot help. The last mode enables both. |

For the combined compiler, choose a fresh directory, replace `restore retained` with `restore foreground`, and append `--mode foreground` to the run command. The `word` switch here enables the filtered early attempt. The `relations` switch enables the deferred integer checks.

The order and relations experiments each extend the baseline separately. The foreground experiment builds on relations. The restore helper applies each prerequisite automatically. Their source patches contain regression tests, Lean models and proof documentation. The models cover selected invariants and assume correct native implementations. The generated host, external solver and system interfaces remain in the trust boundary.

## Checks and limits

All four restored trees reached a byte-identical seed fixed point and produced the same checked `fdu` executable as a fresh build on the development Mac. The relations and foreground studies passed the Lean audit and focused proof, mutation, cache and cross-target checks. Neither cleared the timing rule for independent testing. The complete pre-commit compiler suite is still required before integrating changes into `bootstrap/`. This checkpoint makes no new independent speedup claim.

The combined experiment reduced Z3 calls inside completed proof jobs, with most of the benefit on `fjq`. The compiler still waited for optional checks on `fdu` and `ffd`. An offline replay of the earlier relations study found some pairs that share one counterexample. Before trying batching in the compiler, check whether both requests are available before dispatch and whether failed joint attempts cost more than they save. Keep the existing fallback and require all mandatory proofs.

The [Apple probes](apple/README.md) compare CPU and Metal operations separately. Source comparison uses Git history. Replaying proof lookup and scanning also requires the locally captured trace inputs. No application caches, binaries or recorded proof data are included.
