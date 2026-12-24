import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness theorems and negative counterexamples for the moment at which a buffer that nobody
-- moves is freed (bootstrap/ownership.fire: ownDrop, ownLift, ownCan, ownLends). A loop is a self-call at the end
-- of a function. If a buffer of this round were freed after that call, every round would keep its frame. The
-- compiler frees it before the call, unless the call borrows it: then the call is a real call and no jump.
--
-- Scope: the rule, not the text of ownership.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.EarlyDrop

/-- What a program does with the buffer number `o`. -/
inductive Op where
  | make (o : Nat)
  | read (o : Nat)
  | free (o : Nat)

def Op.buffer : Op → Nat
  | .make o => o
  | .read o => o
  | .free o => o

/-- Which buffers are alive. `none` is a fault: a read or a free of a buffer that is gone. -/
abbrev Alive := Nat → Bool

def set (s : Alive) (o : Nat) (b : Bool) : Alive := fun p => if p = o then b else s p

def step (s : Alive) : Op → Option Alive
  | .make o => if s o then none else some (set s o true)
  | .read o => if s o then some s else none
  | .free o => if s o then some (set s o false) else none

def run (s : Alive) : List Op → Option Alive
  | [] => some s
  | a :: l => (step s a).bind fun t => run t l

theorem set_comm (s : Alive) (o p : Nat) (b c : Bool) (h : o ≠ p) : set (set s o b) p c = set (set s p c) o b := by
  funext q
  simp only [set]
  by_cases h1 : q = p <;> by_cases h2 : q = o <;> simp_all

theorem set_other (s : Alive) (o p : Nat) (b : Bool) (h : p ≠ o) : set s o b p = s p := by simp [set, h]

/-- Freeing `h` and an operation on another buffer change places, faults included. -/
theorem step_swap (s : Alive) (a : Op) (h : Nat) (ha : a.buffer ≠ h) :
    ((step s a).bind fun t => step t (.free h)) = (step s (.free h)).bind fun t => step t a := by
  cases a with
  | make o =>
    have ho : o ≠ h := ha
    by_cases h1 : s o = true <;> by_cases h2 : s h = true <;>
      simp [step, h1, h2, set_other s h o _ ho, set_other s o h _ (Ne.symm ho), set_comm s o h _ _ ho]
  | read o =>
    have ho : o ≠ h := ha
    by_cases h1 : s o = true <;> by_cases h2 : s h = true <;> simp [step, h1, h2, set_other s h o _ ho]
  | free o =>
    have ho : o ≠ h := ha
    by_cases h1 : s o = true <;> by_cases h2 : s h = true <;>
      simp [step, h1, h2, set_other s h o _ ho, set_other s o h _ (Ne.symm ho), set_comm s o h _ _ ho]

theorem run_append (l m : List Op) : ∀ s : Alive, run s (l ++ m) = (run s l).bind fun t => run t m := by
  induction l with
  | nil => intro s; rfl
  | cons a l ih =>
    intro s
    show ((step s a).bind fun t => run t (l ++ m)) = ((step s a).bind fun t => run t l).bind fun t => run t m
    cases step s a with
    | none => rfl
    | some t => exact ih t

/-- `ownDrop`: `h` may go before everything that does not touch it. Same result, same faults. -/
theorem free_early (h : Nat) (l : List Op) (hl : ∀ a ∈ l, a.buffer ≠ h) :
    ∀ s : Alive, run s (l ++ [.free h]) = run s (.free h :: l) := by
  induction l with
  | nil => intro s; rfl
  | cons a l ih =>
    intro s
    have ha := hl a (by simp)
    have ih' := ih fun b hb => hl b (by simp [hb])
    have hs := step_swap s a h ha
    show ((step s a).bind fun t => run t (l ++ [.free h])) =
      (step s (.free h)).bind fun t => (step t a).bind fun u => run u l
    have hr : (fun t => run t (l ++ [.free h])) = fun t => (step t (.free h)).bind fun u => run u l := by
      funext t; exact ih' t
    rw [hr, ← Option.bind_assoc, hs, Option.bind_assoc]

/-- `ownLift`: the arguments of the self-call are worked out first, then `h` goes, then comes the call. -/
theorem self_call_sound (h : Nat) (args call : List Op) (hc : ∀ a ∈ call, a.buffer ≠ h) (s : Alive) :
    run s (args ++ (call ++ [.free h])) = run s (args ++ .free h :: call) := by
  rw [run_append, run_append]
  congr 1
  funext t
  exact free_early h call hc t

/-- `n` rounds that make and read a buffer each and free it after the next round, or before it. -/
def late : Nat → List Op
  | 0 => []
  | n + 1 => [.make n, .read n] ++ (late n ++ [.free n])
def early : Nat → List Op
  | 0 => []
  | n + 1 => [.make n, .read n] ++ .free n :: early n

theorem late_below (n : Nat) : ∀ a ∈ late n, a.buffer < n := by
  induction n with
  | zero => intro a h; cases h
  | succ n ih =>
    intro a h
    simp only [late, List.mem_append, List.mem_cons, List.not_mem_nil, or_false] at h
    rcases h with (h | h) | h | h
    · subst h; exact Nat.lt_succ_self n
    · subst h; exact Nat.lt_succ_self n
    · exact Nat.lt_succ_of_lt (ih a h)
    · subst h; exact Nat.lt_succ_self n

/-- A whole loop does the same, with nothing left to do after its last call. -/
theorem loop_sound (n : Nat) : ∀ s : Alive, run s (late n) = run s (early n) := by
  induction n with
  | zero => intro s; rfl
  | succ n ih =>
    intro s
    have hc : ∀ a ∈ late n, a.buffer ≠ n := fun a h => Nat.ne_of_lt (late_below n a h)
    show run s ([.make n, .read n] ++ (late n ++ [.free n])) = run s ([.make n, .read n] ++ .free n :: early n)
    rw [self_call_sound n _ _ hc, run_append, run_append]
    congr 1
    funext t
    show ((step t (.free n)).bind fun u => run u (late n)) = (step t (.free n)).bind fun u => run u (early n)
    congr 1
    funext u
    exact ih u

/-- If the call borrows the buffer, the early free is wrong: the next round reads it after making one of its own.
    That was the fault of bench/check_moves.py `lent`, `lentName` and `lentView` up to version 0.0.3.12. -/
theorem lent_call_unsound :
    ∃ s : Alive, (run s ([.make 1, .read 0] ++ [.free 0])).isSome = true ∧
      (run s (.free 0 :: [.make 1, .read 0])).isSome = false :=
  ⟨fun p => p == 0, by decide, by decide⟩

/-- An argument that reads the buffer has to be worked out before the free. -/
theorem argument_after_free_unsound :
    ∃ s : Alive, (run s [.read 0, .free 0]).isSome = true ∧ (run s [.free 0, .read 0]).isSome = false :=
  ⟨fun p => p == 0, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``step_swap, ``free_early, ``self_call_sound, ``loop_sound, ``lent_call_unsound, ``argument_after_free_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.EarlyDrop: audited {thms.length} theorems"

run_cmd auditAll

end Fire.EarlyDrop
