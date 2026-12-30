import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveUnchanged

-- The observation is the full logical array, including any tagged hits.
-- Use i = bs.d + 11 and x = sr.status. Assume serial, valid accesses,
-- a pure get and the logical store law at this state. This model makes
-- no claim about C execution, physical layout changes or performance.
abbrev Words := Nat → Nat

def put (a : Words) (i x : Nat) : Words :=
  fun j => if j = i then x else a j

theorem unchanged (a : Words) (i : Nat) : put a i (a i) = a := by
  funext j
  by_cases h : j = i <;> simp [put, h]

theorem guarded {S : Type} (get : S → Words) (set : S → Nat → Nat → S)
    (s : S) (i x : Nat) (law : get (set s i x) = put (get s) i x) :
    get (if get s i ≠ x then set s i x else s) = get (set s i x) := by
  by_cases eq : get s i = x
  · subst x
    rw [ite_eq_right (by simp), law, unchanged]
  · rw [ite_eq_left eq]

-- In [1024, 1040), word 1035 has group 129 and tag 3. A packed
-- payload 5 at that exact tag shadows raw value 3. A raw comparison
-- would suppress the requested change back to 3.
def shadow (i : Nat) : Nat :=
  let u := if i / 8 = 129 then 16 * 5 + 8 + 3 else 0
  if 1024 ≤ i ∧ i < 1040 ∧ u % 16 = 8 + i % 8 then u / 16 else 3

theorem raw_counterexample :
    let i := 1024 + 11
    let raw : Words := fun _ => 3
    let wanted := put shadow i 3
    shadow i = 5 ∧ wanted i = 3 ∧
      (if raw i ≠ 3 then wanted else shadow) i ≠ wanted i := by decide

run_cmd do
  let thms := [``unchanged, ``guarded, ``raw_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveUnchanged: audited {thms.length} theorems"
end Fire.LiveUnchanged
