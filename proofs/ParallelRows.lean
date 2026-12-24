import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

/-!
`parRows(owner, n, width, worker, ...)` hands row `i`, the bytes from `i * width` up to
`i * width + width`, to one worker. `parSum` adds results in the order in which the threads
finish. These are the facts behind both (`bootstrap/atomics.fire`, `runtime/heap.c`):

* a row lies inside the buffer when Fire has proved `n * width ≤ len`,
* two rows share no byte, so two workers cannot write the same one,
* every byte below `n * width` lies in a row,
* a sum modulo 2^64 does not depend on the order of its terms.

They are about the arithmetic, not about the C code or the machine code.
-/

namespace Fire.ParallelRows

/-- `b` is a byte of row `i`. -/
def InRow (width i b : Nat) : Prop := i * width ≤ b ∧ b < i * width + width

theorem row_in_bounds {n width len i b : Nat} (fits : n * width ≤ len) (hi : i < n)
    (h : InRow width i b) : b < len := by
  have : (i + 1) * width ≤ n * width := Nat.mul_le_mul_right width hi
  rw [Nat.add_mul, Nat.one_mul] at this
  exact Nat.lt_of_lt_of_le h.2 (Nat.le_trans this fits)

theorem rows_disjoint {width i j b : Nat} (hi : InRow width i b) (hj : InRow width j b) : i = j := by
  have step : ∀ {x y : Nat}, x < y → InRow width x b → InRow width y b → False := by
    intro x y hxy hx hy
    have : (x + 1) * width ≤ y * width := Nat.mul_le_mul_right width hxy
    rw [Nat.add_mul, Nat.one_mul] at this
    exact Nat.lt_irrefl b (Nat.lt_of_lt_of_le hx.2 (Nat.le_trans this hy.1))
  rcases Nat.lt_trichotomy i j with h | h | h
  · exact (step h hi hj).elim
  · exact h
  · exact (step h hj hi).elim

theorem rows_cover {n width b : Nat} (h : b < n * width) : ∃ i, i < n ∧ InRow width i b := by
  have hw : 0 < width := by
    rcases Nat.eq_zero_or_pos width with rfl | hw
    · simp at h
    · exact hw
  refine ⟨b / width, (Nat.div_lt_iff_lt_mul hw).2 h, Nat.div_mul_le_self b width, ?_⟩
  have := Nat.lt_div_mul_add hw (a := b)
  exact this

/-- The offset `i * width` that the runtime computes with 64-bit words is the exact one. -/
theorem offset_exact {n width i : Nat} (fits : n * width < 2 ^ 64) (hi : i < n) :
    (BitVec.ofNat 64 i * BitVec.ofNat 64 width).toNat = i * width := by
  have : i * width ≤ n * width := Nat.mul_le_mul_right width (Nat.le_of_lt hi)
  rw [BitVec.toNat_mul, BitVec.toNat_ofNat, BitVec.toNat_ofNat, ← Nat.mul_mod]
  exact Nat.mod_eq_of_lt (Nat.lt_of_le_of_lt this fits)

def total (terms : List (BitVec 64)) : BitVec 64 := terms.foldl (· + ·) 0

theorem foldl_add (terms : List (BitVec 64)) (a : BitVec 64) :
    terms.foldl (· + ·) a = a + total terms := by
  induction terms generalizing a with
  | nil => simp [total]
  | cons x xs ih =>
    show xs.foldl (· + ·) (a + x) = a + xs.foldl (· + ·) (0 + x)
    rw [ih, ih (0 + x)]
    simp [BitVec.add_assoc]

theorem total_cons (x : BitVec 64) (xs : List (BitVec 64)) : total (x :: xs) = x + total xs := by
  show xs.foldl (· + ·) (0 + x) = x + total xs
  rw [foldl_add]
  simp

/-- Whatever order the threads finish in, `parSum` returns the same number. -/
theorem total_perm {xs ys : List (BitVec 64)} (h : xs.Perm ys) : total xs = total ys := by
  induction h with
  | nil => rfl
  | cons x _ ih => rw [total_cons, total_cons, ih]
  | swap x y l =>
    rw [total_cons, total_cons, total_cons, total_cons, ← BitVec.add_assoc, ← BitVec.add_assoc,
      BitVec.add_comm y x]
  | trans _ _ ih₁ ih₂ => exact ih₁.trans ih₂

/-- Without the proof that `n * width` does not overflow, a wrapped product looks small
    enough although no row fits. -/
theorem wrapped_product_is_not_enough :
    ∃ n width len i b : Nat, (BitVec.ofNat 64 n * BitVec.ofNat 64 width).toNat ≤ len ∧
      i < n ∧ InRow width i b ∧ ¬ b < len :=
  ⟨2 ^ 61, 8, 0, 0, 0, by decide, by decide, ⟨by decide, by decide⟩, by decide⟩

/-- Rows that start closer together than their width share bytes. -/
theorem overlapping_steps_share :
    ∃ step width i j b : Nat, i ≠ j ∧ (i * step ≤ b ∧ b < i * step + width) ∧
      (j * step ≤ b ∧ b < j * step + width) :=
  ⟨7, 8, 0, 1, 7, by decide, ⟨by decide, by decide⟩, ⟨by decide, by decide⟩⟩

/-- Not every operation allows this: with subtraction the order of the terms matters. -/
theorem difference_depends_on_order :
    ∃ xs ys : List (BitVec 64), xs.Perm ys ∧ xs.foldr (· - ·) 0 ≠ ys.foldr (· - ·) 0 :=
  ⟨[1, 2], [2, 1], List.Perm.swap 2 1 [], by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``row_in_bounds, ``rows_disjoint, ``rows_cover, ``offset_exact, ``total_perm,
    ``wrapped_product_is_not_enough, ``overlapping_steps_share, ``difference_depends_on_order]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.ParallelRows: audited {thms.length} theorems"

run_cmd auditAll

end Fire.ParallelRows
