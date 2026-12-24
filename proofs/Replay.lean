import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Generated from scalar Fire obligations. No solver verdicts are imported as axioms.
set_option autoImplicit false
set_option warningAsError true
set_option linter.unusedVariables false
set_option linter.unusedSimpArgs false
set_option maxHeartbeats 1000000
namespace FireReplay

-- Decode Fire’s wide multiply and unsigned addition overflow obligations.
@[simp] theorem high (x y : BitVec 64) :
    ((x.setWidth 128 * y.setWidth 128).extractLsb 127 64 = BitVec.ofNat 64 0) ↔ x.toNat * y.toNat < 2^64 := by
  have bound := Nat.mul_lt_mul_of_lt_of_lt (x.isLt) (y.isLt)
  rw [BitVec.toNat_eq, BitVec.extractLsb_toNat, BitVec.toNat_mul,
      BitVec.toNat_setWidth_of_le (by decide), BitVec.toNat_setWidth_of_le (by decide),
      Nat.shiftRight_eq_div_pow, Nat.mod_eq_of_lt bound]
  simp
  omega

@[simp] theorem fitsAdd (x y : BitVec 64) : x ≤ x + y ↔ x.toNat + y.toNat < 2^64 := by
  rw [BitVec.le_def, BitVec.toNat_add]
  have hy := y.isLt
  have hx := x.isLt
  omega

-- Conservative bounds for nonlinear products, never assumed on failure.
theorem productBound (a b : Nat) (ha : a ≤ 2^31) (hb : b ≤ 2^31) : a * b ≤ 2^62 :=
  (Nat.mul_le_mul ha hb : a * b ≤ 2^31 * 2^31)

theorem sumBound (a b : Nat) (ha : a ≤ 2^62) (hb : b ≤ 2^62) : a + b < 2^64 := by omega

theorem squareBound (x k limit : Nat) (h : k*k ≤ limit) :
    k ≤ x ∨ x*x % 2^64 < limit := by
  rw [Classical.or_iff_not_imp_left]
  intro lt
  have bound := Nat.mul_lt_mul_of_lt_of_lt (Nat.lt_of_not_ge lt) (Nat.lt_of_not_ge lt)
  have wrap := Nat.mod_le (x*x) (2^64)
  omega

macro "fire_bound" : tactic => `(tactic|
  first
  | omega
  | (apply Nat.mod_lt; omega)
  | (rw [Classical.or_iff_not_imp_left]; intro; apply Nat.mod_lt; omega)
  | (apply squareBound; omega)
  | (apply sumBound <;> first
      | omega
      | (apply Nat.le_trans (Nat.mod_le _ _) <;> first
          | omega
          | (apply productBound <;> omega)))
  | (apply Nat.lt_of_le_of_lt (productBound _ _ (by omega) (by omega)); decide))

-- These lemmas justify the two optional word remainder rewrites. A replay
-- still has to prove the relevant bound separately at each use site.
theorem modReset (a b : BitVec 64) (h : a ≤ b) : a % b = if a = b then 0 else a := by
  split
  · subst a; simp
  · apply BitVec.eq_of_toNat_eq
    simp only [BitVec.le_def, BitVec.toNat_eq, BitVec.toNat_umod] at *
    apply Nat.mod_eq_of_lt; omega

theorem modSubtract (a b : BitVec 64) (h : a >>> 1 < b) :
    a % b = if a ≥ b then a - b else a := by
  rw [BitVec.lt_def, BitVec.toNat_ushiftRight, Nat.shiftRight_eq_div_pow] at h
  apply BitVec.eq_of_toNat_eq
  rw [BitVec.toNat_umod]
  split
  · rename_i ge
    rw [BitVec.toNat_sub_of_le ge, Nat.mod_eq_sub_mod (BitVec.le_def.mp ge)]
    apply Nat.mod_eq_of_lt; omega
  · rename_i lt
    apply Nat.mod_eq_of_lt
    simp only [ge_iff_le, BitVec.le_def] at lt
    omega

macro "fire_prove" : tactic => `(tactic|
  first
  | rfl
  | decide
  | (try simp only [ge_iff_le, high, fitsAdd] at *) <;>
    (simp [-Nat.mod_mul_mod, -Nat.mul_mod_mod, BitVec.smtUDiv_eq, BitVec.le_def, BitVec.lt_def,
           BitVec.toNat_eq, BitVec.toNat_add, BitVec.toNat_sub, BitVec.toNat_mul, BitVec.toNat_udiv,
           BitVec.toNat_umod, BitVec.toNat_ofNat, BitVec.toNat_ushiftRight,
           Nat.shiftRight_eq_div_pow, BitVec.toNat_setWidth, BitVec.extractLsb_toNat] at * <;>
      (repeat' split at *) <;>
      (try simp [-Nat.mod_mul_mod, -Nat.mul_mod_mod, BitVec.toNat_add, BitVec.toNat_sub, BitVec.toNat_mul,
                 BitVec.toNat_udiv, BitVec.toNat_umod, BitVec.toNat_ofNat] at *) <;> fire_bound)
  | grind
  -- Bool goals: simp puts the bodies of Fire functions in place of their calls, and grind tries both
  -- values of a name. Or go through all values: `decide` alone is stuck on a name.
  | (simp at * <;> grind)
  | decide +revert)

-- Check the transitive dependencies of each generated theorem, including
-- witness proofs. Missing declarations, sorryAx and native oracles fail here.
def audit (count : Nat) : Lean.Elab.Command.CommandElabM Unit := do
  for i in [1:count + 1] do
    let name := Lean.Name.str `FireReplay s!"obligation_{i}"
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"FireReplay: audited {count} obligations"

end FireReplay
