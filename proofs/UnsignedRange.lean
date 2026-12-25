import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model of foRange in bootstrap/fold.fire, after foBound has turned the two
-- comparisons into inclusive bounds on a single already-evaluated u64 name.
-- The subtraction is Bit.sub, so it wraps when x is below the lower bound.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.UnsignedRange

abbrev W := BitVec 64

theorem inside (x lo hi : W) (ordered : lo ≤ hi) :
    x - lo ≤ hi - lo ↔ lo ≤ x ∧ x ≤ hi := by
  simp only [BitVec.le_def, BitVec.toNat_sub] at *
  omega

theorem outside (x lo hi : W) (ordered : lo ≤ hi) :
    hi - lo < x - lo ↔ x < lo ∨ hi < x := by
  have h := inside x lo hi ordered
  simp only [BitVec.lt_def, BitVec.le_def] at *
  omega

-- An open end must admit an in-range successor or predecessor.
theorem strict_lower (x k : W) (small : k < 4096#64) :
    k < x ↔ k + 1#64 ≤ x := by
  simp only [BitVec.lt_def, BitVec.le_def, BitVec.toNat_add, BitVec.toNat_ofNat] at *
  omega

theorem strict_upper (x k : W) (positive : 0#64 < k) :
    x < k ↔ x ≤ k - 1#64 := by
  have := k.isLt
  simp only [BitVec.lt_def, BitVec.le_def, BitVec.toNat_sub, BitVec.toNat_ofNat] at *
  omega

theorem reversed_bounds :
    ∃ x lo hi : W, hi < lo ∧ x - lo ≤ hi - lo ∧ ¬ (lo ≤ x ∧ x ≤ hi) :=
  ⟨0, 2, 1, by decide⟩

theorem different_names :
    ∃ x y lo hi : W, lo ≤ hi ∧ lo ≤ x ∧ y ≤ hi ∧ ¬ (y - lo ≤ hi - lo) :=
  ⟨2, 0, 1, 2, by decide⟩

theorem zero_upper :
    ∃ x : W, x ≤ 0 - 1 ∧ ¬ (x < 0) := ⟨0, by decide⟩

run_cmd do
  for name in [``inside, ``outside, ``strict_lower, ``strict_upper, ``reversed_bounds, ``different_names, ``zero_upper] do
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.UnsignedRange
