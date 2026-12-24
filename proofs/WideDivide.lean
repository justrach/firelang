import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness theorems and negative counterexamples for `mulHigh` and `divWide` of the library
-- (std/std.fire), which x86-64 compiles to MUL and DIV and ARM64 to UMULH (bootstrap/xfunction.fire: xStdOp,
-- bootstrap/generate.fire: cgFun). Words are natural numbers below 2^64. MUL and UMULH give the high half of the
-- product. DIV divides rdx * 2^64 + rax and faults if the quotient has more than 64 bits.
--
-- Scope: the rules, not the text of those files (see docs/formal-compiler-proofs.md). The two-digit division that
-- runs in place of DIV on ARM64 is tested against Python (bench/check_numbers.py), not proved here.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.WideDivide

def W : Nat := 2 ^ 64
def H : Nat := 2 ^ 32

/-- The body of `std.mulHigh`, with every sum and product taken mod 2^64 as in Fire. -/
def mulHigh (a b : Nat) : Nat :=
  let a0 := a % H; let a1 := a / H; let b0 := b % H; let b1 := b / H
  let mid := (a1 * b0 % W + (a0 * b0 % W) / H) % W
  let low := (a0 * b1 % W + mid % H) % W
  ((a1 * b1 % W + mid / H) % W + low / H) % W

theorem digit_product {x y : Nat} (hx : x < H) (hy : y < H) : x * y ≤ (H - 1) * (H - 1) :=
  Nat.mul_le_mul (Nat.le_sub_one_of_lt hx) (Nat.le_sub_one_of_lt hy)

/-- The long multiplication never wraps and gives what the instruction gives. -/
theorem mulHigh_sound (a b : Nat) (ha : a < W) (hb : b < W) : mulHigh a b = a * b / W := by
  have hH : 0 < H := by decide
  have a0 : a % H < H := Nat.mod_lt _ hH
  have b0 : b % H < H := Nat.mod_lt _ hH
  have a1 : a / H < H := Nat.div_lt_of_lt_mul (by simpa [W, H] using ha)
  have b1 : b / H < H := Nat.div_lt_of_lt_mul (by simpa [W, H] using hb)
  have p00 := digit_product a0 b0
  have p10 := digit_product a1 b0
  have p01 := digit_product a0 b1
  have p11 := digit_product a1 b1
  have ea : a = H * (a / H) + a % H := (Nat.div_add_mod a H).symm
  have eb : b = H * (b / H) + b % H := (Nat.div_add_mod b H).symm
  have e : a * b = H * H * (a / H * (b / H)) + H * (a / H * (b % H)) + H * (a % H * (b / H)) + a % H * (b % H) := by
    conv => lhs; rw [ea, eb]
    simp only [Nat.mul_add, Nat.mul_left_comm, Nat.mul_comm, Nat.add_assoc, Nat.add_left_comm, Nat.add_comm]
  rw [e]
  simp only [mulHigh]
  generalize a / H * (b / H) = x11 at *
  generalize a / H * (b % H) = x10 at *
  generalize a % H * (b / H) = x01 at *
  generalize a % H * (b % H) = x00 at *
  simp only [W, H] at *
  omega

/-- What `xStdOp` runs: divide h first unless h < d, then DIV. `none` is the fault. -/
def div (rdx rax d : Nat) : Option Nat := if d = 0 ∨ W ≤ (rdx * W + rax) / d then none else some ((rdx * W + rax) / d)
def divWide (h l d : Nat) : Option Nat := if h < d then div h l d else if d = 0 then some 0 else div (h % d) l d

theorem quotient_fits (r l d : Nat) (hr : r < d) (hl : l < W) : (r * W + l) / d < W := by
  refine Nat.div_lt_of_lt_mul ?_
  calc r * W + l < r * W + W := Nat.add_lt_add_left hl _
    _ = (r + 1) * W := by rw [Nat.add_mul, Nat.one_mul]
    _ ≤ d * W := Nat.mul_le_mul_right _ hr

/-- It never faults, and gives the low half of the quotient. -/
theorem divWide_sound (h l d : Nat) (hl : l < W) (hd : 0 < d) : divWide h l d = some ((h * W + l) / d % W) := by
  have key : ∀ r, r < d → div r l d = some ((r * W + l) / d) := by
    intro r hr
    have := quotient_fits r l d hr hl
    simp [div, Nat.ne_of_gt hd, Nat.not_le.mpr this]
  unfold divWide
  by_cases h1 : h < d
  · simp only [h1, ↓reduceIte]; rw [key h h1, Nat.mod_eq_of_lt (quotient_fits h l d h1 hl)]
  · simp only [h1, Nat.ne_of_gt hd, ↓reduceIte]; rw [key _ (Nat.mod_lt _ hd)]
    have e : h * W + l = (h % d * W + l) + d * (h / d * W) := by
      conv => lhs; rw [← Nat.div_add_mod h d]
      rw [Nat.add_mul, Nat.mul_assoc]; omega
    rw [e, Nat.add_mul_div_left _ _ hd, Nat.add_mul_mod_self_right,
      Nat.mod_eq_of_lt (quotient_fits _ l d (Nat.mod_lt _ hd) hl)]

theorem divWide_zero (h l : Nat) : divWide h l 0 = some 0 := by simp [divWide]

/-- Without the first division DIV faults. -/
theorem divide_at_once_unsound : ∃ h l d : Nat, 0 < d ∧ div h l d = none ∧ (divWide h l d).isSome = true :=
  ⟨1, 0, 1, by decide, by decide, by decide⟩

/-- Leaving out the carry of the middle digits gives another number. -/
theorem no_carry_unsound : ∃ a b : Nat, a < W ∧ b < W ∧ a / H * (b / H) + a / H * (b % H) / H + a % H * (b / H) / H ≠ a * b / W :=
  ⟨W - 1, W - 1, by decide, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``mulHigh_sound, ``quotient_fits, ``divWide_sound, ``divWide_zero, ``divide_at_once_unsound, ``no_carry_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.WideDivide: audited {thms.length} theorems"

run_cmd auditAll

end Fire.WideDivide
