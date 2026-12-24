import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

/-
What holds behind a loop (`bootstrap/stmt.fire`, `stTell`; `bootstrap/proof.fire`, `smTold`).

A loop is a function that calls itself. Its requirements hold when it is called, and every round proves them for the
next call. The names that it changes come back to the caller, the last ones through memory, where the solver knows
nothing about them. The compiler then assumes the requirements for the values that came back.

* `behind`: that is right, because a loop without `break` ends where a round begins.
* `behind_break`: with `break` it is wrong, since the body may have changed something before.
* `behind_kept`: a name that the loop does not change may keep the value that the caller knows.
* `behind_lost`: a name that the loop changes and does not hand back may not (`stLost`).

These are theorems about a model of the rule, not about the compiler's source.
-/

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopExit

variable {S : Type}

/-- `Runs c step s t`: the loop with the condition `c` begins with `s` and ends with `t`. -/
inductive Runs (c : S → Prop) (step : S → S) : S → S → Prop where
  | stop {s : S} : ¬ c s → Runs c step s s
  | round {s t : S} : c s → Runs c step (step s) t → Runs c step s t

/-- What every round keeps holds behind the loop, and its condition is false there. -/
theorem behind {c : S → Prop} {step : S → S} {G : S → Prop} (keep : ∀ s, c s → G s → G (step s))
    {s t : S} (run : Runs c step s t) (start : G s) : G t ∧ ¬ c t := by
  induction run with
  | stop h => exact ⟨start, h⟩
  | round h _ ih => exact ih (keep _ h start)

/-- A loop whose body may also leave with `break`: `out s` is the state at that moment. -/
inductive RunsBreak (c : S → Prop) (step : S → S) (out : S → Option S) : S → S → Prop where
  | stop {s : S} : ¬ c s → RunsBreak c step out s s
  | leave {s t : S} : c s → out s = some t → RunsBreak c step out s t
  | round {s t : S} : c s → out s = none → RunsBreak c step out (step s) t → RunsBreak c step out s t

/-- With `break` a requirement that every whole round keeps can be false behind the loop: here the body makes a buffer
of 8 bytes one of 2 bytes and leaves. -/
theorem behind_break : ∃ (c : Nat → Prop) (step : Nat → Nat) (out : Nat → Option Nat) (G : Nat → Prop) (s t : Nat),
    (∀ s, c s → G s → G (step s)) ∧ RunsBreak c step out s t ∧ G s ∧ ¬ G t :=
  ⟨fun _ => True, id, fun _ => some 2, fun n => n = 8, 8, 2, fun _ _ h => h, .leave trivial rfl, rfl, by decide⟩

/-- `A` comes back to the caller, `B` does not. If no round changes `B`, the caller may use the value it knows. -/
theorem behind_kept {A B : Type} {c : A × B → Prop} {step : A × B → A × B} {G : A × B → Prop}
    (keep : ∀ s, c s → G s → G (step s)) (same : ∀ s, (step s).2 = s.2)
    {s t : A × B} (run : Runs c step s t) (start : G s) : G (t.1, s.2) := by
  have h : t.2 = s.2 := by
    clear start keep
    induction run with
    | stop _ => rfl
    | round _ _ ih => exact ih.trans (same _)
  have g : G t := (behind keep run start).1
  rw [← h]
  exact g

/-- If the loop changes `B`, the requirement can be false for the old value: here an index `k < n` becomes 0 while a
buffer of `n = 9` bytes becomes one of 1 byte. The caller still knows `k = 7`. -/
theorem behind_lost : ∃ (c : Nat × Nat → Prop) (step : Nat × Nat → Nat × Nat) (G : Nat × Nat → Prop) (s t : Nat × Nat),
    (∀ s, c s → G s → G (step s)) ∧ Runs c step s t ∧ G s ∧ ¬ G (t.1, s.2) :=
  ⟨fun s => s.1 ≠ 1, fun _ => (1, 0), fun s => s.2 < s.1, (9, 7), (1, 0), fun _ _ _ => Nat.zero_lt_one,
    .round (by decide) (.stop (by decide)), by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``behind, ``behind_break, ``behind_kept, ``behind_lost]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopExit: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopExit
