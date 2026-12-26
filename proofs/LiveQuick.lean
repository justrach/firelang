import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveQuick

-- Model the integer image as a sufficient but incomplete proof. Z3 and
-- the image translation are trusted to make an unsat reply sound. Only
-- the worker changes. An unknown answer is a miss, so the ordinary
-- compiler retries the original query with its original budget.
structure Goal where
  assumptions : List Nat
  claim : Nat
  budget : Nat

inductive Reply where
  | unsat
  | sat
  | unknown
  deriving DecidableEq

def replay (worker main : Goal → Reply) (g : Goal) : Reply :=
  if worker g = .unknown then main g else worker g

theorem replay_sound (valid : Goal → Prop) (worker main : Goal → Reply)
    (workerSound : ∀ g, worker g = .unsat → valid g)
    (mainSound : ∀ g, main g = .unsat → valid g)
    (g : Goal) (accepted : replay worker main g = .unsat) : valid g := by
  unfold replay at accepted
  split at accepted
  · exact mainSound g accepted
  · exact workerSound g accepted

theorem unknown_falls_back (worker main : Goal → Reply) (g : Goal)
    (unknown : worker g = .unknown) : replay worker main g = main g := by
  simp [replay, unknown]

-- Conflating an inconclusive worker with a satisfiable image can lose
-- a proof the ordinary solver could have discharged.
theorem missing_retry_loses_proof :
    ∃ g : Goal, ∃ worker main : Goal → Reply, worker g = .unknown ∧
      worker g ≠ .unsat ∧ replay worker main g = .unsat :=
  ⟨⟨[], 0, 300000⟩, fun _ => .unknown, fun _ => .unsat, by simp [replay]⟩

-- Treating an inconclusive worker as a proof could accept an invalid goal.
theorem unknown_as_proof_unsound :
    ∃ g : Goal, ∃ worker main : Goal → Reply, worker g ≠ .sat ∧
      main g = .sat ∧ replay worker main g ≠ .unsat :=
  ⟨⟨[], 0, 300000⟩, fun _ => .unknown, fun _ => .sat, by simp [replay]⟩

run_cmd do
  for name in [``replay_sound, ``unknown_falls_back, ``missing_retry_loses_proof,
               ``unknown_as_proof_unsound] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveQuick
