# Formal Compiler Proofs & `anthropics/rattle` Roadmap

Fire pairs Z3-checked user contracts (`./firec check` / `./firec --axioms`) with stock Lean 4 proofs under [`proofs/`](../proofs/) (pinned in [`lean-toolchain`](../lean-toolchain) to `leanprover/lean4:v4.36.0`) and automated enforcement via [`bench/check_audit_policy.py`](../bench/check_audit_policy.py) and [`.github/workflows/proofs.yml`](../.github/workflows/proofs.yml).

This follows the core discipline popularized by Anthropic's [`anthropics/rattle`](https://github.com/anthropics/rattle) (Apache-2.0): state assumptions explicitly, keep the Trusted Computing Base (TCB) honest, forbid solver verdicts or `sorry` as axioms, and push verification toward emitted machine bytes.

## Proof Modules (`proofs/*.lean`)

| Module | `bootstrap/*.fire` Target | Soundness Theorems | Negative Counterexamples | Axiom Audit |
|---|---|---|---|---|
| [`proofs/Extract.lean`](../proofs/Extract.lean) | ARM64 `UBFX` bit-field extraction | `divModPow2_extract` | — | stock Lean 4 |
| [`proofs/Frame.lean`](../proofs/Frame.lean) | ARM64 64-bit `LDP`/`STP` frame pairs | `pairFields`, `pairStore`, `pairRead` | — | stock Lean 4 |
| [`proofs/Replay.lean`](../proofs/Replay.lean) | `./fire verify` Z3-to-Lean scalar replay | `high`, `fitsAdd`, `productBound`, `sumBound`, `squareBound`, `modReset`, `modSubtract` | — | `FireReplay.audit` (`Lean.collectAxioms`) |
| [`proofs/JumpThread.lean`](../proofs/JumpThread.lean) | `loop.fire` (`cell 165`, `loopInvCond`, `loopArmPush`), `xloop.fire` (`xlTR`, `xlIv`, `xlBI`), `xgenerate.fire` | `stepArms_append_skipped`, `jumpThread_topLevel_sound`, `jumpThread_catchall_sound` | `mutGuard_bypass_unsound` (`scan`/`scanReg`), `neq_as_eq_unsound` (`neqLoop`), `duplicate_arm_overwrite_unsound` | `Lean.collectAxioms` (6 theorems) |
| [`proofs/BranchCse.lean`](../proofs/BranchCse.lean) | `loop.fire` (`loopSaveCse`/`loopRestCse`, `loopImmLd`, `loopLoad`/`loopStore`), `bytebuf.fire` (`loopFloatD`/`loopFloatLoad`), `xloop.fire` (`xlSH`/`xlPK`/`xlHoist`), `fold.fire` (`foldBind`/`foldCopy`) | `branch_save_restore_preserves_valid`, `sameHandle_preserves_pin`, `evalI_pure_mem`, `evalI_pure_val_indep`, `inline_pure_no_capture_sound`, `floatD_preserves_live_sound` | `partial_clear_breaks_hoist_validity` (`02_nbody`), `width_mismatch_cse_unsound`, `scratch_clobber_store_addr_unsound` (`fawk`), `swap_and_realloc_break_pin`, `inline_resubst_capture_unsound`, `floatD_clobber_d0_unsound` (`fawk`) | `Lean.collectAxioms` (12 theorems) |
| [`proofs/X64Probe.lean`](../proofs/X64Probe.lean) | `xloop.fire` x86-64 `push`/`pop` bytes, `xlProbe`/`xlEH` multi-bound probing (`xlHN(248)`), and `xgenerate.fire` `xInvoke` Nat-slot guard | `encodePush_decode_roundtrip`, `encodePop_decode_roundtrip`, `xlProbe_pass_restores_rsp_and_iv`, `xlProbe_fail_with_pop_restores_rsp_and_iv`, `xInvoke_gprHome_not_nat_sound`, `xlProbe_or_bounds_sound` | `xlProbe_missing_pop_corrupts_rsp_and_iv` (`axpy2` `macos-x64` `SIGSEGV`), `xInvoke_gprHome_as_nat_unsound` (`files.fire` `linux-x64` `SIGSEGV`), `xlProbe_skip_second_bound_unsound` (`byteFind`) | `Lean.collectAxioms` (9 theorems) |
| [`proofs/NeonBytes.lean`](../proofs/NeonBytes.lean) | `neon_bytes.fire`, `fsearch` & arXiv SIMD idioms (`asciiFoldMask`, `addp.16b`, `shrn #4`, `uadalp`/`addv`, `byteFindClass`, `byteFindNot4`, Lemire 1-`tbl`, `pmull` prefix-XOR, 2-table nibble class, Teddy-8, Hyperflex-16) | `asciiFoldMask_sound`, `neonPack64_bit_sound`, `shrn4_lane_bit_sound`, `countBatch_no_overflow_sound`, `byteFindClass_sound`, `byteFindNot4_sound`, `lemireTbl1_sound`, `pmull_prefixXor64_sound`, `nibbleClass_sound`, `teddy8_no_false_negatives_sound`, `hyperflex16_assoc_sound` | `asciiFoldMask_nonletter_unsound`, `neonPack64_wrong_weight_unsound`, `shrn4_nonmask_lane_unsound`, `countBatch_256_wraps_unsound`, `byteFindClass_hi256_trunc_unsound`, `byteFindNot4_gt255_unsound`, `lemireTbl1_collision_unsound`, `prefixXor64_escaped_quote_unsound`, `nibbleClass_bits256_unsound`, `teddy8_lo_only_collision_unsound`, `hyperflex16_unmasked_ge16_unsound` | `Lean.collectAxioms` (22 theorems) |

All three compiler-soundness modules compile with `set_option autoImplicit false` and `set_option warningAsError true`, contain zero `sorry`, zero `admit`, and zero custom `axiom` declarations, and audit every proved theorem via `Lean.collectAxioms` to allow only `{propext, Classical.choice, Quot.sound}`.

## Running Locally

```sh
python3 -B bench/check_audit_policy.py --lean-only --require-lean
python3 -B bench/check_audit_policy.py --source-only
```

`--lean-only` strips comments/strings (including nested `/- ... -/` block comments) to reject `sorry`, `admit`, and `axiom` declarations before invoking stock `lean` on every file in `proofs/*.lean`.

## Honest Trusted Computing Base (TCB)

Following [`rattle/docs/THREAT_MODEL.md`](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md), keep what is proved distinct from what is assumed:

| Layer | Status | What Is Actually Guaranteed |
|---|---|---|
| User contracts & scalar proofs (`./firec check`) | **Z3-proved** (`mode: checked`) | Arithmetic overflow, bounds, preconditions, ownership moves, and contracts inside checked Fire functions. |
| Scalar obligations via `./fire verify` | **Dual-checked** (Z3 + Lean 4) | Same obligations replayed in stock Lean 4 without accepting Z3 verdicts as axioms (`proofs/Replay.lean`). |
| Compiler pass invariants (`proofs/{JumpThread,BranchCse,X64Probe}.lean`) | **Model-level Lean 4 proofs** | Proves the exact mathematical invariants (and concrete failure counterexamples) for the abstract pass models and `push`/`pop` byte encodings. Does **not** prove the entire `bootstrap/*.fire` implementation refines the model. |
| Self-hosted compiler (`bootstrap/*.fire`) & `fnav` | **Trusted (`--system`)** | Verified by stage 2 = stage 3 fixed-point bootstrap, 22 `bench/check_*.py` differential/fuzz suites, and mutation checks — not yet formally verified end-to-end. |
| C11 runtime shims (`runtime/os.c`, `runtime/heap.c`, `runtime/float.c`) | **Trusted FFI axioms** | Disclosed verbatim per binary by `./firec --axioms` and `nm`/`readelf -d` (`otool -L` on Darwin). |
| Physical CPU / OS kernel | **Tested, not proved** | Hardware and OS behavior outside any formal ISA model. |

## Roadmap: Adopting `anthropics/rattle`'s `x86-model` (Apache-2.0)

`anthropics/rattle` provides [`x86-model/`](https://github.com/anthropics/rattle/tree/main/x86-model), an Apache-2.0 formal executable model of x86-64 processors and Linux user-space processes (`x86`, `x86-user`, `x86-run`, `x86-demo`). Verified compatibility facts as of this branch:

- `x86-model/lean-toolchain` pins `leanprover/lean4:v4.33.1`, whereas Fire pins `leanprover/lean4:v4.36.0` (aligning toolchains or keeping `x86-model` in an isolated sub-package avoids churn).
- `x86-run` requires **x86-64 Linux 6.7+** and a C compiler; the Lean model packages (`x86`, `x86-user`, `x86-demo`) build on other hosts.
- `x86-demo` demonstrates the end-to-end theorem pattern (`CompilerCorrect` -> `X86.Encode.Portable` -> `X86User.Correct`).

### Phased Adoption Plan

1. **Phase 1 (done on this branch):** Model-level Lean 4 soundness proofs and bug counterexamples (`JumpThread.lean`, `BranchCse.lean`, `X64Probe.lean`) + hard `Lean.collectAxioms` and `sorry`/`admit`/`axiom` CI gate (`bench/check_audit_policy.py --lean-only --require-lean`, `.github/workflows/proofs.yml`) + `AGENTS.md` Rule 13.
2. **Phase 2 (Linux CI runner validation):** Run Fire's `--linux-x64` `hbench` and pure-Fire CLI ELFs under `x86-model/x86-run` on x86-64 Linux 6.7+ CI runners to validate emitted machine bytes against the formal x86-64-v3 / Linux semantics.
3. **Phase 3 (translation validation certificates):** Extend `bootstrap/xloop.fire` / `xgenerate.fire` to emit per-function IR/instruction certificates for `--linux-x64` functions and check them in Lean 4 directly against `X86.Encode.Portable` and `X86User.Correct` — closing the model-to-implementation gap without growing `bootstrap/*.fire` past its 512 KiB budget.
