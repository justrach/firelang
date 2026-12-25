import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.ProofWorkers

-- Model the record acceptance check in workers.fire. The caller has checked
-- the first k bytes of an immutable prefix in a previous call for this worker.
-- A mode includes the choice of solver and its resource limit.
structure Query where
  context : List UInt8
  scope : List UInt8
  mode : Nat

def sameRecord (k : Nat) (q r : Query) : Prop :=
  q.context.length = r.context.length ∧
  q.mode = r.mode ∧ q.scope = r.scope ∧
  q.context.drop k = r.context.drop k

theorem replay_sound {q r : Query} {k : Nat}
    (checked : q.context.take k = r.context.take k)
    (next : sameRecord k q r) (verdict : Query → Prop)
    (answer : verdict r) : verdict q := by
  obtain ⟨_, mode, localEq, delta⟩ := next
  have ctx : q.context = r.context := by
    calc
      q.context = q.context.take k ++ q.context.drop k := (List.take_append_drop k _).symm
      _ = r.context.take k ++ r.context.drop k := by rw [checked, delta]
      _ = r.context := List.take_append_drop k _
  cases q; cases r
  simp only at ctx mode localEq
  cases ctx; cases mode; cases localEq
  exact answer

-- A one-byte definition changed between two queries of the same length.
-- A prefix-length test without the comparison of the new bytes could reuse
-- an affirmative answer to a different question.
theorem unchecked_delta_unsound :
    ∃ q r : Query, q.context.length = r.context.length ∧
      q.context.take 1 = r.context.take 1 ∧ q.scope = r.scope ∧ q.mode = r.mode ∧
      r.context[1]? = some 1 ∧ q.context[1]? ≠ some 1 :=
  ⟨⟨[0,0], [2], 154⟩, ⟨[0,1], [2], 154⟩, by decide⟩

-- Model one projection used for the incremental store. An independent fact
-- about an unused name can be omitted only when some value satisfies it.
theorem omit_independent_fact {α β : Type} (goal : α → Prop)
    (fact : β → Prop) (feasible : ∃ y, fact y) :
    (∃ x y, goal x ∧ fact y) ↔ ∃ x, goal x := by
  constructor
  · rintro ⟨x, _, g, _⟩; exact ⟨x, g⟩
  · rintro ⟨x, g⟩; obtain ⟨y, f⟩ := feasible; exact ⟨x, y, g, f⟩

theorem omit_related_fact_unsound :
    (∃ x : Nat, x = 0) ∧ ¬ ∃ x : Nat, x = 0 ∧ x = 1 := by
  exact ⟨⟨0, rfl⟩, by rintro ⟨x, rfl, h⟩; contradiction⟩

run_cmd do
  for name in [``replay_sound, ``unchecked_delta_unsound, ``omit_independent_fact,
               ``omit_related_fact_unsound] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.ProofWorkers
