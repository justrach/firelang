import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveOwner

-- The context includes every emitted requirement and its dependencies.
-- A bit-vector satisfiability check does not advance the batch ordinal.
structure Query where
  context : List Nat
  budget : Nat
  deriving DecidableEq

inductive Role where
  | parent
  | owner
  | other
  deriving DecidableEq

inductive Reply where
  | sat
  | unsat
  | unknown

def append (q : Query) (requirements : List Nat) : Query :=
  {q with context := q.context ++ requirements}

-- SD appends all requirements even if a speculative worker skips the
-- satisfiability test. A guess stays on the ordinary path in every role.
def visit (solve : Query → Reply) (role : Role) (batch guess : Bool)
    (q : Query) (requirements : List Nat) : Query × Option Reply :=
  let full := append q requirements
  (full, if batch && !guess && role == .other then none else some (solve full))

theorem speculative_walk (solve : Query → Reply) (q : Query) (rs : List Nat) :
    visit solve .other true false q rs = (append q rs, none) := rfl

theorem checked_walk (solve : Query → Reply) (role : Role) (batch guess : Bool)
    (q : Query) (rs : List Nat) (check : role ≠ .other ∨ guess = true ∨ batch = false) :
    visit solve role batch guess q rs = (append q rs, some (solve (append q rs))) := by
  rcases check with h | h | h <;> simp [visit, h]

-- A speculative result never enters the log. As in wFind, a missing or
-- mismatched record triggers the parent's own check of its current query.
def record (role : Role) (v : Query × Option Reply) : Option (Query × Reply) :=
  if role = .owner then v.2.map (v.1, ·) else none

def decide (main : Query → Reply) (q : Query) : Option (Query × Reply) → Reply
  | none => main q
  | some (key, answer) => if key = q then answer else main q

theorem owner_sound (valid : Query → Reply → Prop) (main worker : Query → Reply)
    (hm : ∀ q, valid q (main q)) (hw : ∀ q, valid q (worker q))
    (role : Role) (batch guess : Bool) (prior current : Query) (rs : List Nat) :
    valid current (decide main current (record role (visit worker role batch guess prior rs))) := by
  by_cases h : role = .owner
  · subst role
    simp [visit, record, decide]
    split
    · next eq => rw [eq]; exact hw _
    · exact hm _
  · simpa [record, h, decide] using hm current

-- Absence of a speculative record is no evidence of satisfiability.
-- Here the requirements say both x = 0 and x = 1.
theorem skipping_parent_unsound :
    (visit (fun _ => .unsat) .other true false ⟨[], 12000000⟩ [0, 1]).2 = none ∧
    ¬ ∃ x : Nat, x = 0 ∧ x = 1 := by
  refine ⟨rfl, ?_⟩
  rintro ⟨x, hx, hy⟩
  omega

run_cmd do
  for name in [``speculative_walk, ``checked_walk, ``owner_sound, ``skipping_parent_unsound] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveOwner
