import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness theorems and negative counterexamples for the x86-64 register code of ways
-- out of a loop, functions without a loop, and names bound inside a test (bootstrap/xloop.fire:
-- xlEx/xlRx/xlLeaf, xlSv/xlRs, xlTryET, xlLb/xlKp). The compiler records in which register each name
-- is. Code that may not run, or that was taken back, must not leave its changes in that record.
--
-- Scope: the rules, not the text of xloop.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.ExitArms

/-- One instruction: copy the register `src` to `dst`. -/
structure Move where
  dst : Nat
  src : Nat

def step (s : Nat → Nat) (m : Move) : Nat → Nat := fun p => if p = m.dst then s m.src else s p
def run (s : Nat → Nat) (code : List Move) : Nat → Nat := code.foldl step s

/-- Every live name's value is in the register that the record names. -/
def Valid (live : List Nat) (home env s : Nat → Nat) : Prop := ∀ n ∈ live, s (home n) = env n

/-- The record after moving the name `n` to the register `free`. -/
def moved (home : Nat → Nat) (n free : Nat) : Nat → Nat := fun m => if m = n then free else home m

/-- Moving names out of their registers, one after the other: the new record and the code. -/
def spills : (Nat → Nat) → List (Nat × Nat) → (Nat → Nat) × List Move
  | home, [] => (home, [])
  | home, (n, free) :: rest => ((spills (moved home n free) rest).1, ⟨free, home n⟩ :: (spills (moved home n free) rest).2)

/-- Every register that is taken holds no live name at that moment. -/
def Fits (live : List Nat) : (Nat → Nat) → List (Nat × Nat) → Prop
  | _, [] => True
  | home, (n, free) :: rest => (∀ m ∈ live, home m ≠ free) ∧ Fits live (moved home n free) rest

theorem spill_sound (live : List Nat) (home env s : Nat → Nat) (n free : Nat)
    (h : Valid live home env s) (hf : ∀ m ∈ live, home m ≠ free) :
    Valid live (moved home n free) env (step s ⟨free, home n⟩) := by
  intro m hm
  by_cases e : m = n
  · subst e
    simp [moved, step, h m hm]
  · simp [moved, step, e, hf m hm, h m hm]

theorem spills_sound (live : List Nat) (env : Nat → Nat) (l : List (Nat × Nat)) :
    ∀ (home s : Nat → Nat), Fits live home l → Valid live home env s →
      Valid live (spills home l).1 env (run s (spills home l).2) := by
  induction l with
  | nil => intro home s _ h; exact h
  | cons a rest ih =>
    intro home s hf h
    exact ih _ _ hf.2 (spill_sound live home env s a.1 a.2 h hf.1)

/-- What the machine did when it reaches the code behind an arm: ran it, or jumped over it.
    Code that the compiler took back after a failed attempt was never run either. -/
def behind (ran : Bool) (code : List Move) (s : Nat → Nat) : Nat → Nat := if ran then run s code else s

/-- `xlRx` and `xlTryET`: inside the arm the new record is right, behind it the old one, restored. -/
theorem arm_restored_sound (live : List Nat) (home env s : Nat → Nat) (l : List (Nat × Nat))
    (hf : Fits live home l) (h : Valid live home env s) :
    Valid live (spills home l).1 env (behind true (spills home l).2 s) ∧
    Valid live home env (behind false (spills home l).2 s) :=
  ⟨spills_sound live env l home s hf h, h⟩

/-- Keeping the arm's record reads a register that was never written: the crash of
    bench/miscompiled/condition_tried_twice.fire. -/
theorem arm_not_restored_unsound :
    ∃ (live : List Nat) (home env s : Nat → Nat) (l : List (Nat × Nat)),
      Fits live home l ∧ Valid live home env s ∧
      ¬ Valid live (spills home l).1 env (behind false (spills home l).2 s) := by
  refine ⟨[0], id, fun _ => 7, fun p => if p = 0 then 7 else 0, [(0, 9)], ?_, ?_, ?_⟩
  · simp [Fits]
  · simp [Valid]
  · simp [Valid, spills, moved, behind]

/-- `xlKp`: the right side of `&&` may be skipped, and both ways go on with one record. That is
    right if the code writes no register that holds a live name. -/
theorem skipped_test_sound (live : List Nat) (home env : Nat → Nat) (code : List Move)
    (hw : ∀ m ∈ code, ∀ n ∈ live, home n ≠ m.dst) (ran : Bool) :
    ∀ s : Nat → Nat, Valid live home env s → Valid live home env (behind ran code s) := by
  cases ran with
  | false => intro s h; exact h
  | true =>
    induction code with
    | nil => intro s h; exact h
    | cons a rest ih =>
      intro s h
      apply ih (fun m hm => hw m (List.mem_cons_of_mem a hm))
      intro n hn
      simp [step, hw a List.mem_cons_self n hn, h n hn]

/-- If it moves a name and uses the register again, no record is right on both ways. -/
theorem skipped_test_spill_unsound :
    ∃ (home env s : Nat → Nat) (code : List Move),
      Valid [0] home env s ∧ Valid [0] (moved home 0 9) env (behind true code s) ∧
      ¬ ∃ r, Valid [0] (moved home 0 r) env (behind true code s) ∧ Valid [0] (moved home 0 r) env (behind false code s) := by
  refine ⟨id, fun _ => 7, fun p => if p = 0 then 7 else 1, [⟨9, 0⟩, ⟨0, 1⟩], ?_, ?_, ?_⟩
  · simp [Valid]
  · simp [Valid, moved, behind, run, step]
  · intro ⟨r, h1, h2⟩
    have a := h1 0 (by simp)
    have b := h2 0 (by simp)
    simp [moved, behind, run, step] at a b
    subst b
    simp at a

/-- `a - b` in the register of `b` (xlBit): negate it, then add `a`. -/
theorem sub_in_place_sound (a b : BitVec 64) : -b + a = a - b := by bv_decide

/-- Without the negation, or with the operands of `sub` the other way round, it is another number. -/
theorem sub_in_place_unsound :
    ∃ a b : BitVec 64, b + a ≠ a - b ∧ b - a ≠ a - b := ⟨2, 1, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``spill_sound, ``spills_sound, ``arm_restored_sound, ``arm_not_restored_unsound,
    ``skipped_test_sound, ``skipped_test_spill_unsound, ``sub_in_place_sound, ``sub_in_place_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.ExitArms: audited {thms.length} theorems"

run_cmd auditAll

end Fire.ExitArms
