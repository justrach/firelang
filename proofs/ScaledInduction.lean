import Std
import Lean

/-!
# Cached strides and the preheader probe (`xloop.fire`)

Two x86-64 loop passes that shipped without a theorem and were wrong in 0.0.3.12.

* `xlBumpScale` / `xlBumpC` keep `g = p * k` across a self-call. They may add `k` only when
  the new argument is `p + 1` for the same `p` (`xlInc`). `walk(m, i + 1, i + 1)` is not.
* `xlProbe` tests the bounds once with `i = stop - 1` and drops them from the loop. That
  is sound for a bound that is invariant, or grows with `i` without wrapping (`xlMn`).

These are statements about models of the passes. Nothing here reads `bootstrap/*.fire`;
`bench/check_x64_miscompiles.py` and `bench/fuzz_regloop.py` test the compiler itself.
-/
set_option autoImplicit false

namespace Fire.ScaledInduction

/-- A tail argument as `xlInc` sees it: `q + c` for a parameter `q`, or anything else. -/
inductive Arg where
  | addImm (q : Nat) (c : BitVec 64)
  | other (v : (Nat → BitVec 64) → BitVec 64)

def Arg.eval (env : Nat → BitVec 64) : Arg → BitVec 64
  | .addImm q c => env q + c
  | .other v => v env

/-- 0.0.3.12: any `_ + 1` advanced the cached product. -/
def bumpOld (env : Nat → BitVec 64) (g k : BitVec 64) (_p : Nat) (a : Arg) : BitVec 64 :=
  match a with
  | .addImm _ c => if c = 1#64 then g + k else a.eval env * k
  | .other _ => a.eval env * k

/-- Now: only `p + 1` for this very `p`. -/
def bumpNew (env : Nat → BitVec 64) (g k : BitVec 64) (p : Nat) (a : Arg) : BitVec 64 :=
  match a with
  | .addImm q c => if c = 1#64 ∧ q = p then g + k else a.eval env * k
  | .other _ => a.eval env * k

/-- `g = p * k` holds again after the self-call, for every tail argument. -/
theorem bumpNew_sound (env : Nat → BitVec 64) (g k : BitVec 64) (p : Nat) (a : Arg)
    (hinv : g = env p * k) : bumpNew env g k p a = a.eval env * k := by
  cases a with
  | other v => rfl
  | addImm q c =>
    simp only [bumpNew, Arg.eval]
    split
    · rename_i h; obtain ⟨rfl, rfl⟩ := h; rw [hinv, BitVec.add_mul]; simp
    · rfl

/-- `i = 0`, `j = 3`, stride 56, new `j := i + 1`. -/
theorem bumpOld_unsound :
    ∃ env g k p a, g = env p * k ∧ bumpOld env g k p a ≠ a.eval env * k :=
  ⟨fun n => if n = 0 then 0#64 else 3#64, 168#64, 56#64, 1, .addImm 0 1#64, by decide, by decide⟩

/-- A cache for `(p, k)` answers only for the same parameter and the same multiplier. -/
theorem strideCache_sound (env : Nat → BitVec 64) (g k k' : BitVec 64) (p q : Nat)
    (hinv : g = env p * k) (hp : q = p) (hk : k' = k) : g = env q * k' := by
  subst hp; subst hk; exact hinv

/-- `m[j*48] := 5; m[j*40] := 6` with one cached product. -/
theorem strideCache_ignoring_multiplier_unsound :
    ∃ (env : Nat → BitVec 64) (g k k' : BitVec 64) (p : Nat), g = env p * k ∧ g ≠ env p * k' :=
  ⟨fun _ => 1#64, 48#64, 48#64, 40#64, 0, by decide, by decide⟩

/-- A bound that does not decrease with the counter needs only the last test. -/
theorem probe_monotone_sound (idx : Nat → Nat) (stop len i : Nat)
    (hmono : ∀ a b, a ≤ b → idx a ≤ idx b) (hprobe : idx (stop - 1) < len) (hi : i < stop) :
    idx i < len :=
  Nat.lt_of_le_of_lt (hmono i (stop - 1) (by omega)) hprobe

/-- What a run from counter `i0` and limit `n0` reaches, when each turn sets the limit to `upd n`. -/
inductive Reach (upd : Nat → Nat) (i0 n0 : Nat) : Nat → Nat → Prop
  | start : Reach upd i0 n0 i0 n0
  | step {i n : Nat} : Reach upd i0 n0 i n → i < n → Reach upd i0 n0 (i + 1) (upd n)

theorem limit_fixed {upd : Nat → Nat} (hfix : ∀ n, upd n = n) {i0 n0 i n : Nat}
    (h : Reach upd i0 n0 i n) : n = n0 := by
  induction h with
  | start => rfl
  | step _ _ ih => rw [hfix, ih]

/-- The preheader tests the last index of the *first* limit. That covers the whole run if the
self-call passes the limit on unchanged, which `xlProbe` now requires (`xlIvA`). -/
theorem probe_fixed_limit_sound (upd idx : Nat → Nat) (hfix : ∀ n, upd n = n)
    (hmono : ∀ a b, a ≤ b → idx a ≤ idx b) (len i0 n0 i n : Nat) (hprobe : idx (n0 - 1) < len)
    (h : Reach upd i0 n0 i n) (hi : i < n) : idx i < len :=
  probe_monotone_sound idx n0 len i hmono hprobe (limit_fixed hfix h ▸ hi)

/-- `fillGrow(m, i + 1, n + 2)` from `(0, 4)` on four bytes: the test of index 3 passes, and the
run writes index 4. -/
theorem probe_growing_limit_unsound :
    ∃ (upd : Nat → Nat) (len i0 n0 i n : Nat),
      n0 - 1 < len ∧ Reach upd i0 n0 i n ∧ i < n ∧ ¬ i < len :=
  ⟨(· + 2), 4, 0, 4, 4, 12, by decide,
    .step (.step (.step (.step .start (by decide)) (by decide)) (by decide)) (by decide),
    by decide, by decide⟩

/-- `base + i` with an unchanged base: the probe tests that the base is below 2^31, so no sum wraps
and the last index is the largest. -/
theorem probe_base_sound (base last i len : BitVec 64) (hb : base < 0x80000000#64)
    (hl : last < 0x80000000#64) (hi : i ≤ last) (hprobe : base + last < len) : base + i < len := by
  bv_omega

/-- Without that test: base 2^64 - 2 and ten turns end at index 7, but start 2 before the buffer. -/
theorem probe_base_wraps_unsound :
    ∃ base last i len : BitVec 64, i ≤ last ∧ base + last < len ∧ ¬ base + i < len :=
  ⟨0xfffffffffffffffe#64, 9#64, 0#64, 64#64, by decide, by decide, by decide⟩

/-- An invariant bound is covered by the same test. -/
theorem probe_invariant_sound (c len stop i : Nat) (hprobe : c < len) (_hi : i < stop) : c < len :=
  hprobe

/-! `xlMn` budgets 32 bits above a counter below 2^31: `+ c` takes one bit, `* k` with
`k < 4096` takes twelve, `<< s` takes `s`. Within the budget the 64-bit value is the exact
one, so the order of the counters carries over. -/

theorem add_fits (x c b : Nat) (hx : x < 2 ^ b) (hc : c < 2 ^ b) : x + c < 2 ^ (b + 1) := by
  rw [Nat.pow_succ]; omega

theorem mul_fits (x k b : Nat) (hx : x < 2 ^ b) (hk : k < 2 ^ 12) : x * k < 2 ^ (b + 12) := by
  rw [Nat.pow_add]; exact Nat.mul_lt_mul_of_lt_of_le hx (Nat.le_of_lt hk) (by decide)

theorem shl_fits (x s b : Nat) (hx : x < 2 ^ b) : x * 2 ^ s < 2 ^ (b + s) := by
  rw [Nat.pow_add]; exact Nat.mul_lt_mul_of_pos_right hx (Nat.two_pow_pos s)

/-- Affine index `i * k + c` in 64-bit arithmetic, tested only at the last counter. -/
theorem probe_affine_sound (i top k c len : BitVec 64)
    (hfit : top.toNat * k.toNat + c.toNat < 2 ^ 64) (hi : i ≤ top)
    (hprobe : top * k + c < len) : i * k + c < len := by
  have hi' : i.toNat ≤ top.toNat := BitVec.le_def.mp hi
  have hm : i.toNat * k.toNat ≤ top.toNat * k.toNat := Nat.mul_le_mul_right _ hi'
  rw [BitVec.lt_def] at hprobe ⊢
  simp only [BitVec.toNat_add, BitVec.toNat_mul, Nat.mod_add_mod] at hprobe ⊢
  rw [Nat.mod_eq_of_lt hfit] at hprobe
  rw [Nat.mod_eq_of_lt (by omega)]
  omega

/-- Two cursors: `i < n || j < len` with `j` advancing by 300. The test says nothing about `j`. -/
theorem probe_other_cursor_unsound : ∃ (idx : Nat → Nat) (stop len : Nat),
    stop > 0 ∧ idx 0 < len ∧ ∃ t, t < stop ∧ ¬ idx t < len :=
  ⟨fun t => 300 * t, 3, 16, by decide, by decide, 1, by decide, by decide⟩

/-- `Bit.mul(i, 8) > len - 8` at `i = 2^61` wraps to 0 and passes. -/
theorem probe_wrapping_scale_unsound : ∃ (stop len : BitVec 64),
    ¬ ((stop - 1#64) * 8#64).toNat > (len - 8#64).toNat ∧
      ∃ i : BitVec 64, i < stop ∧ (i * 8#64).toNat > (len - 8#64).toNat :=
  ⟨2305843009213693953#64, 16#64, by decide, 2#64, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let mut count : Nat := 0
  for (name, info) in (← Lean.getEnv).constants.map₂.toList do
    if let .thmInfo _ := info then
      count := count + 1
      for ax in ← Lean.collectAxioms name do
        unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
          throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.ScaledInduction: no theorem uses a forbidden axiom ({count} checked, with generated ones)"

run_cmd auditAll

end Fire.ScaledInduction
