import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveWitness

-- A model M interprets the entire integer image, including functions and
-- data types. The probe adds equalities on generated integer variables.
-- It keeps every global assertion, local assumption, and the negated goal.
-- Only an ordinary UNSAT result permits the optional transformation.
structure Question (M : Type) where
  mode : Nat
  remainder : Bool
  globalFacts : M → Prop
  localFacts : M → Prop
  claim : M → Prop

structure Assignment (M : Type) where
  read : M → Int
  value : Int

variable {M : Type}

def Holds (q : Question M) (m : M) : Prop :=
  q.globalFacts m ∧ q.localFacts m ∧ ¬ q.claim m

def Sat (q : Question M) : Prop := ∃ m, Holds q m

def SatWith (q : Question M) (extra : List (Assignment M)) : Prop :=
  ∃ m, Holds q m ∧ ∀ a ∈ extra, a.read m = a.value

theorem forget_assignments (q : Question M) (extra : List (Assignment M))
    (h : SatWith q extra) : Sat q := by
  obtain ⟨m, hm, _⟩ := h
  exact ⟨m, hm⟩

-- The shadow solver starts empty on reset. Otherwise its already loaded
-- commands must be an exact prefix on the same handle. The suffix is
-- replayed before the fresh push. The assignment list belongs only to
-- that push, so no assignment is in either persistent command stream.
theorem replay_suffix (loaded delta : List Nat) :
    loaded ++ (loaded ++ delta).drop loaded.length = loaded ++ delta := by
  simp

inductive Reply where
  | sat | unsat | unknown | error
  deriving DecidableEq

structure Probe (M : Type) where
  extra : List (Assignment M)
  exactInput : Bool
  answer : Reply
  shadowDepth : Option Nat
  ordinaryDepth : Option Nat

-- exactInput includes the tracked handle, prefix, unmodified scope and
-- budget. Missing or malformed depth reports are none. An unchanged
-- ordinary prefix inherits the previously verified level zero.
abbrev Accept (q : Question M) (p : Probe M) : Prop :=
  q.mode = 20000 ∧ q.remainder = true ∧ p.exactInput = true ∧
  p.answer = .sat ∧ p.shadowDepth = some 0 ∧ p.ordinaryDepth = some 0

-- If loading the ordinary prefix fails, ordinary denotes the result of
-- replaying the complete original script after reset, at its own budget.
def resolve (q : Question M) (p : Probe M) (ordinary : Reply) : Reply :=
  if Accept q p then .sat else ordinary

-- Assumes a truthful SAT response for the exact strengthened script in
-- the independent solver. No inference from UNKNOWN or UNSAT is needed.
def Truthful (q : Question M) (p : Probe M) : Prop :=
  p.exactInput = true → p.answer = .sat → p.shadowDepth = some 0 →
  SatWith q p.extra

theorem accepted_sat (q : Question M) (p : Probe M)
    (ok : Truthful q p) (hit : Accept q p) : Sat q := by
  obtain ⟨_, _, exactInput, answer, depth, _⟩ := hit
  exact forget_assignments q p.extra (ok exactInput answer depth)

theorem fallback (q : Question M) (p : Probe M) (ordinary : Reply)
    (miss : ¬ Accept q p) : resolve q p ordinary = ordinary := by
  simp [resolve, miss]

theorem bad_stack_falls_back (q : Question M) (p : Probe M) (ordinary : Reply)
    (bad : p.shadowDepth ≠ some 0 ∨ p.ordinaryDepth ≠ some 0) :
    resolve q p ordinary = ordinary := by
  apply fallback
  rintro ⟨_, _, _, _, shadow, main⟩
  exact bad.elim (fun h => h shadow) (fun h => h main)

theorem other_reply_falls_back (q : Question M) (p : Probe M) (ordinary : Reply)
    (bad : p.answer ≠ .sat) : resolve q p ordinary = ordinary := by
  apply fallback
  rintro ⟨_, _, _, reply, _, _⟩
  exact bad reply

theorem mandatory_and_bv_unchanged (q : Question M) (p : Probe M) (ordinary : Reply)
    (outside : q.mode ≠ 20000 ∨ q.remainder = false) :
    resolve q p ordinary = ordinary := by
  apply fallback
  rintro ⟨mode, marked, _⟩
  rcases outside with h | h
  · exact h mode
  · simp [h] at marked

-- This direction needs no solver assumption whatsoever.
theorem no_new_permission (q : Question M) (p : Probe M) (ordinary : Reply)
    (permit : resolve q p ordinary = .unsat) : ordinary = .unsat := by
  unfold resolve at permit
  split at permit
  · contradiction
  · exact permit

-- SAT can replace UNKNOWN without changing the optional decision. Both
-- decline the rewrite. Equivalence concerns just this decision, not solver
-- runtime, resource history, or equality of all subsequent Z3 responses.
theorem same_permission (q : Question M) (p : Probe M) (ordinary : Reply)
    (ok : Truthful q p) (sound : ordinary = .unsat → ¬ Sat q) :
    resolve q p ordinary = .unsat ↔ ordinary = .unsat := by
  refine ⟨no_new_permission q p ordinary, ?_⟩
  intro proved
  have miss : ¬ Accept q p := fun hit => sound proved (accepted_sat q p ok hit)
  exact (fallback q p ordinary miss).trans proved

private def zeroClaim : Question Int :=
  ⟨20000, true, fun _ => True, fun _ => True, fun x => x = 0⟩

private def assign (n : Int) : Assignment Int := ⟨id, n⟩

-- Omitting a global assertion permits a spurious witness for a valid goal.
theorem dropped_global_counterexample :
    SatWith zeroClaim [assign 1] ∧ ¬ Sat {zeroClaim with globalFacts := fun x => x = 0} := by
  constructor
  · refine ⟨1, ⟨trivial, trivial, by simp [zeroClaim]⟩, ?_⟩
    simp [assign]
  · rintro ⟨_, hx, _, ne⟩
    exact ne hx

-- Restricting a variable can turn SAT into UNSAT. That UNSAT may neither
-- permit a rewrite nor leak into a later check through a missing pop.
theorem restricted_unsat_counterexample :
    Sat zeroClaim ∧ ¬ SatWith zeroClaim [assign 0] := by
  refine ⟨⟨1, trivial, trivial, by simp [zeroClaim]⟩, ?_⟩
  rintro ⟨_, ⟨_, _, ne⟩, h⟩
  exact ne (h (assign 0) (by simp))

-- Treating a failed candidate as a reason to decline the rewrite can lose
-- an ordinary proof even when the check is flagged and both stacks are clean.
theorem unknown_counterexample :
    let q := {zeroClaim with globalFacts := fun x => x = 0}
    let p : Probe Int := ⟨[assign 1], true, .unknown, some 0, some 0⟩
    ¬ Sat q ∧ resolve q p .unsat = .unsat := by
  exact ⟨dropped_global_counterexample.2, by decide⟩

run_cmd do
  for name in [``forget_assignments, ``replay_suffix, ``accepted_sat, ``fallback,
               ``bad_stack_falls_back, ``other_reply_falls_back, ``mandatory_and_bv_unchanged,
               ``no_new_permission, ``same_permission, ``dropped_global_counterexample,
               ``restricted_unsat_counterexample, ``unknown_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveWitness
