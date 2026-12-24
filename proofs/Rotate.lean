/-
Rotations: `yRo`, `yLo` and `y32` in bootstrap/loop.fire.

Fire has shifts but no rotation. SHA-256, BLAKE3, ChaCha20 and many random number generators write one as
the or, xor or sum of `x >> k` and `x << (64 - k)`, or of `x >> k` and `x << (32 - k)` for a 32-bit number
in a 64-bit word. Both back ends compile that to one instruction: `ror` on the 64-bit register, or on its
low half, which clears the high half.

Invariant. The 64-bit form holds for every `x`. The 32-bit form needs three things: `x < 2^32` (`y32`), a
reduction to 32 bits of the whole or of the left shift (`yLo`), and shifts that add up to 32. This file
proves that these are enough, and that `x < 2^32` cannot be left out.
-/
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true
set_option linter.unusedSimpArgs false

namespace FireRotate

abbrev Word := BitVec 64

/-- What the 32-bit rotate instruction leaves in the 64-bit register. -/
def ror32 (x : Word) (k : Nat) : Word := ((x.setWidth 32).rotateRight k).setWidth 64

/-- `x < 2^32`: no bit at or above 32. -/
def Below32 (x : Word) : Prop := ∀ i, 32 ≤ i → x.getLsbD i = false

/-- The reduction `e % 2^32`, or `e & 0xffffffff`. -/
def low (x : Word) : Word := (x.setWidth 32).setWidth 64

/-! ## What `yLo` and `y32` accept -/

theorem low_eq_mod (x : Word) : (low x).toNat = x.toNat % 2 ^ 32 := by
  simp [low, BitVec.toNat_setWidth]; omega

theorem low_eq_and (x : Word) : low x = x &&& 0xffffffff#64 := by
  apply BitVec.eq_of_toNat_eq
  rw [low_eq_mod, BitVec.toNat_and]
  exact (Nat.and_two_pow_sub_one_eq_mod x.toNat 32).symm

theorem below32_iff (x : Word) : Below32 x ↔ x.toNat < 2 ^ 32 := by
  constructor
  · intro h
    apply Nat.lt_pow_two_of_testBit
    intro i hi
    have := h i hi
    simpa [BitVec.getLsbD] using this
  · intro h i hi
    have : x.toNat < 2 ^ i := Nat.lt_of_lt_of_le h (Nat.pow_le_pow_right (by decide) hi)
    simpa [BitVec.getLsbD] using Nat.testBit_lt_two_pow this

theorem below_low (x : Word) : Below32 (low x) := by
  intro i hi; simp [low, BitVec.getLsbD_setWidth]; omega

theorem below_and_left (x y : Word) (h : Below32 x) : Below32 (x &&& y) := by
  intro i hi; simp [h i hi]

theorem below_and_right (x y : Word) (h : Below32 y) : Below32 (x &&& y) := by
  intro i hi; simp [h i hi]

theorem below_or (x y : Word) (h : Below32 x) (g : Below32 y) : Below32 (x ||| y) := by
  intro i hi; simp [h i hi, g i hi]

theorem below_xor (x y : Word) (h : Below32 x) (g : Below32 y) : Below32 (x ^^^ y) := by
  intro i hi; simp [h i hi, g i hi]

theorem below_shr (x : Word) (k : Nat) (h : Below32 x) : Below32 (x >>> k) := by
  intro i hi; simp [h (k + i) (by omega)]

theorem below_shr_far (x : Word) (k : Nat) (h : 32 ≤ k) : Below32 (x >>> k) := by
  intro i hi; simp; exact BitVec.getLsbD_of_ge x (k + i) (by omega)

/-! ## The two forms -/

/-- The shifted parts have no bit in common, so or, xor and sum agree. -/
theorem parts_disjoint (x : Word) (n k : Nat) (hx : ∀ i, n ≤ i → x.getLsbD i = false) :
    (x >>> k) &&& (x <<< (n - k)) = 0#64 := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  by_cases h : i < n - k
  · simp [h]
  · simp [hx (k + i) (by omega)]

theorem all_below (x : Word) : ∀ i, 64 ≤ i → x.getLsbD i = false := fun i h => BitVec.getLsbD_of_ge x i h

theorem rotate64_or (x : Word) (k : Nat) (h : k < 64) : x >>> k ||| x <<< (64 - k) = x.rotateRight k := by
  rw [BitVec.rotateRight_def, Nat.mod_eq_of_lt h]

/-- Without a common bit, xor is or. -/
theorem xor_eq_or (a b : Word) (d : a &&& b = 0#64) : a ^^^ b = a ||| b := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  have := congrArg (fun v => v.getLsbD i) d
  simp only [BitVec.getLsbD_and, BitVec.getLsbD_zero] at this
  simp only [BitVec.getLsbD_xor, BitVec.getLsbD_or]
  revert this
  cases a.getLsbD i <;> cases b.getLsbD i <;> decide

theorem rotate64_xor (x : Word) (k : Nat) (h : k < 64) : x >>> k ^^^ x <<< (64 - k) = x.rotateRight k := by
  rw [xor_eq_or _ _ (parts_disjoint x 64 k (all_below x)), rotate64_or x k h]

theorem rotate64_add (x : Word) (k : Nat) (h : k < 64) : x >>> k + x <<< (64 - k) = x.rotateRight k := by
  rw [← rotate64_or x k h]
  exact BitVec.add_eq_or_of_and_eq_zero _ _ (parts_disjoint x 64 k (all_below x))

/-- One bit of the 32-bit rotation. -/
theorem ror32_bit (x : Word) (k i : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    (ror32 x k).getLsbD i = (decide (i < 32) && (x.getLsbD (k + i) || (decide (32 - k ≤ i) && x.getLsbD (i - (32 - k))))) := by
  by_cases hi : i < 32
  · by_cases c : i < 32 - k
    · have e : k + i < 32 := by omega
      simp [ror32, BitVec.getLsbD_setWidth, BitVec.getLsbD_rotateRight, Nat.mod_eq_of_lt h, hi, c, e, show i < 64 by omega,
        show ¬ (32 - k ≤ i) by omega]
    · have e : i - (32 - k) < 32 := by omega
      simp [ror32, BitVec.getLsbD_setWidth, BitVec.getLsbD_rotateRight, Nat.mod_eq_of_lt h, hi, c, e, show i < 64 by omega,
        show 32 - k ≤ i by omega, hx (k + i) (by omega)]
  · simp only [hi, decide_false, Bool.false_and]
    exact below_low (x := ((x.setWidth 32).rotateRight k).setWidth 64) i (by omega) |> fun q => by
      simpa [ror32, low] using q

/-- The left shift is reduced: `x >> k | (x << (32 - k)) % 2^32`. -/
theorem rotate32_or_part (x : Word) (k : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    x >>> k ||| low (x <<< (32 - k)) = ror32 x k := by
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  rw [ror32_bit x k i hk h hx]
  by_cases c : i < 32
  · by_cases d : i < 32 - k
    · simp [low, BitVec.getLsbD_setWidth, c, d, hi, show ¬ (32 - k ≤ i) by omega]
    · simp [low, BitVec.getLsbD_setWidth, c, d, hi, show 32 - k ≤ i by omega]
  · simp [low, BitVec.getLsbD_setWidth, c, hx (k + i) (by omega)]

/-- The whole is reduced: `(x >> k | x << (32 - k)) % 2^32`. -/
theorem rotate32_or (x : Word) (k : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    low (x >>> k ||| x <<< (32 - k)) = ror32 x k := by
  rw [← rotate32_or_part x k hk h hx]
  have b := below_shr x k hx
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  by_cases c : i < 32
  · simp [low, BitVec.getLsbD_setWidth, c, hi]
  · have := b i (by omega)
    simp only [BitVec.getLsbD_ushiftRight] at this
    simp [low, BitVec.getLsbD_setWidth, c, this]

theorem rotate32_xor (x : Word) (k : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    low (x >>> k ^^^ x <<< (32 - k)) = ror32 x k := by
  rw [xor_eq_or _ _ (parts_disjoint x 32 k hx), rotate32_or x k hk h hx]

theorem rotate32_add (x : Word) (k : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    low (x >>> k + x <<< (32 - k)) = ror32 x k := by
  rw [BitVec.add_eq_or_of_and_eq_zero _ _ (parts_disjoint x 32 k hx), rotate32_or x k hk h hx]

theorem low_disjoint (x : Word) (k : Nat) (hx : Below32 x) : (x >>> k) &&& low (x <<< (32 - k)) = 0#64 := by
  have d := parts_disjoint x 32 k hx
  apply BitVec.eq_of_getLsbD_eq
  intro i hi
  have := congrArg (fun v => v.getLsbD i) d
  simp only [BitVec.getLsbD_and, BitVec.getLsbD_zero] at this
  simp only [low, BitVec.getLsbD_and, BitVec.getLsbD_setWidth, BitVec.getLsbD_zero]
  revert this
  cases (x >>> k).getLsbD i <;> cases (x <<< (32 - k)).getLsbD i <;> simp

theorem rotate32_add_part (x : Word) (k : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    x >>> k + low (x <<< (32 - k)) = ror32 x k := by
  rw [BitVec.add_eq_or_of_and_eq_zero _ _ (low_disjoint x k hx), rotate32_or_part x k hk h hx]

theorem rotate32_xor_part (x : Word) (k : Nat) (hk : 0 < k) (h : k < 32) (hx : Below32 x) :
    x >>> k ^^^ low (x <<< (32 - k)) = ror32 x k := by
  rw [xor_eq_or _ _ (low_disjoint x k hx), rotate32_or_part x k hk h hx]

/-! ## What goes wrong without a condition -/

/-- `x < 2^32` is needed: for x = 2^32 the shift brings a bit down that the 32-bit instruction does not see. -/
theorem rotate32_wide_unsound : ∃ x : Word, ¬ Below32 x ∧ low (x >>> 1 ||| x <<< 31) ≠ ror32 x 1 :=
  ⟨0x100000000#64, fun h => absurd (h 32 (by decide)) (by decide), by decide⟩

/-- An or is below 2^32 only if both sides are. -/
theorem below_or_one_side_unsound : ∃ x y : Word, Below32 x ∧ ¬ Below32 (x ||| y) :=
  ⟨0#64, 0x100000000#64, fun i _ => by simp, fun h => absurd (h 32 (by decide)) (by decide)⟩

/-- The shifts must add up to the width. -/
theorem other_shift_unsound : ∃ x : Word, x >>> 8 ||| x <<< 24 ≠ x.rotateRight 8 := ⟨1#64, by decide⟩

/-- Without the reduction the sum keeps the bits above 32. -/
theorem rotate32_not_reduced_unsound : ∃ x : Word, Below32 x ∧ x >>> 1 ||| x <<< 31 ≠ ror32 x 1 :=
  ⟨2#64, (below32_iff _).2 (by decide), by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``low_eq_mod, ``low_eq_and, ``below32_iff, ``below_low, ``below_and_left, ``below_and_right, ``below_or,
    ``below_xor, ``below_shr, ``below_shr_far, ``rotate64_or, ``rotate64_xor, ``rotate64_add, ``rotate32_or_part,
    ``rotate32_or, ``rotate32_xor, ``rotate32_add, ``rotate32_add_part, ``rotate32_xor_part, ``rotate32_wide_unsound,
    ``below_or_one_side_unsound, ``other_shift_unsound, ``rotate32_not_reduced_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"FireRotate: audited {thms.length} theorems"

run_cmd auditAll

end FireRotate
