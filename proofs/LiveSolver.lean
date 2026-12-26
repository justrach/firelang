import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveSolver

-- One context for one logic. Each Nat stands for an arbitrary fact in
-- the active script. This models isolation at the edit boundary, assuming
-- the solver implements (reset) and executes the supplied script faithfully.
structure State where
  edit : Nat
  facts : List Nat

structure Query where
  edit : Nat
  reset : Bool
  facts : List Nat
  budget : Nat

def update (old : State) (q : Query) : Option State :=
  if q.edit < old.edit then none
  else if old.edit ≠ q.edit ∧ q.reset = false then none
  else some ⟨q.edit, (if q.reset then [] else old.facts) ++ q.facts⟩

-- An accepted edit starts from the same facts as a fresh solver, even
-- if the old context retained declarations or assertions from a failed edit.
theorem reset_sound {old fresh : State} {q : Query} (changed : old.edit ≠ q.edit)
    (accepted : update old q = some fresh) : fresh = ⟨q.edit, q.facts⟩ := by
  unfold update at accepted
  split at accepted
  · contradiction
  split at accepted
  · contradiction
  · rename_i guardOK
    have reset : q.reset = true := by
      cases r : q.reset with
      | true => rfl
      | false => exact False.elim (guardOK ⟨changed, r⟩)
    simpa [reset] using accepted.symm

theorem fresh_equivalent {old fresh : State} {q : Query} (changed : old.edit ≠ q.edit)
    (accepted : update old q = some fresh) (check : List Nat → Nat → Prop) :
    check fresh.facts q.budget ↔ check q.facts q.budget := by
  rw [reset_sound changed accepted]

-- Assigning x = 0 is satisfiable. Retaining x = 1 could falsely prove
-- a theorem by turning a satisfiable counterexample into a contradiction.
def satisfiable (facts : List Nat) : Prop := ∃ x : Nat, ∀ y ∈ facts, x = y

theorem stale_assertions_unsound :
    update ⟨1, [1]⟩ ⟨2, false, [0], 500⟩ = none ∧
    satisfiable [0] ∧ ¬ satisfiable ([1] ++ [0]) := by
  refine ⟨rfl, ⟨0, by simp⟩, ?_⟩
  rintro ⟨x, h⟩
  have h1 := h 1 (by simp)
  have h0 := h 0 (by simp)
  omega

run_cmd do
  for name in [``reset_sound, ``fresh_equivalent, ``stale_assertions_unsound] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveSolver
