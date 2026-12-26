import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model of the resident compiler's front end. A stage observes its input and
-- reads of compiler state. Writes restore cells such as the parser cursor,
-- continuation link and inferred types. Emission appends SMT text to the
-- current buffer. The next stage sees the new state even on a cache hit.
--
-- The trace is a specification. An implementation may compare whole ranges
-- or copy snapshots. It must cover all observed inputs and reproduce every
-- relevant effect. This model does not verify the selection of ranges, the
-- representation of pointers or the solver.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.FrontCache

-- The parse prefix must include speculative reads, even at EOF. A successful
-- comparison up to the high-water mark agrees on each such observation.
theorem prefix_sound (old new : List UInt8) (high i : Nat)
    (same : old.take high = new.take high) (read : i < high) :
    old[i]? = new[i]? := by
  rw [← List.getElem?_take_of_lt (l := old) read, same, List.getElem?_take_of_lt read]

structure State where
  cell : Nat → Nat
  smt : List UInt8

def store (s : State) (i v : Nat) : State :=
  { s with cell := fun j => if j = i then v else s.cell j }

def append (s : State) (bytes : List UInt8) : State :=
  { s with smt := s.smt ++ bytes }

-- The next operation may depend on a value just read, even after a write
-- to that same cell. A result can include a diagnostic or a continuation.
inductive Stage (α : Type) where
  | done (answer : α)
  | read (index : Nat) (next : Nat → Stage α)
  | write (index value : Nat) (next : Stage α)
  | emit (bytes : List UInt8) (next : Stage α)

inductive Event where
  | read (index value : Nat)
  | write (index value : Nat)
  | emit (bytes : List UInt8)

variable {α β : Type}

def run : Stage α → State → α × State
  | .done a, s => (a, s)
  | .read i k, s => run (k (s.cell i)) s
  | .write i v k, s => run k (store s i v)
  | .emit bytes k, s => run k (append s bytes)

def record : Stage α → State → List Event
  | .done _, _ => []
  | .read i k, s => .read i (s.cell i) :: record (k (s.cell i)) s
  | .write i v k, s => .write i v :: record k (store s i v)
  | .emit bytes k, s => .emit bytes :: record k (append s bytes)

def replay : List Event → State → Option State
  | [], s => some s
  | .read i v :: tail, s => if s.cell i = v then replay tail s else none
  | .write i v :: tail, s => replay tail (store s i v)
  | .emit bytes :: tail, s => replay tail (append s bytes)

-- A hit restores exactly the state a fresh run would produce. Unobserved
-- cells may differ between edits and must retain their new values.
theorem replay_sound (p : Stage α) (old new out : State)
    (hit : replay (record p old) new = some out) :
    run p new = ((run p old).1, out) := by
  induction p generalizing old new with
  | done a =>
    simp only [record, replay, Option.some.injEq] at hit
    subst out
    rfl
  | read i k ih =>
    simp only [record, replay] at hit
    split at hit
    · rename_i eq
      rw [run, run, eq]
      exact ih (old.cell i) old new hit
    · contradiction
  | write i v k ih => exact ih (store old i v) (store new i v) hit
  | emit bytes k ih => exact ih (append old bytes) (append new bytes) hit

-- The stage is determined by its exact local input. The current suffix can
-- inspect the returned value, the restored state and any new input of its own.
abbrev Input := List UInt8

def resume (stage : Input → Stage α) (suffix : α × State → β)
    (a b : Input) (old new : State) : β :=
  if a = b then
    match replay (record (stage a) old) new with
    | some out => suffix ((run (stage a) old).1, out)
    | none => suffix (run (stage b) new)
  else suffix (run (stage b) new)

theorem resume_sound (stage : Input → Stage α) (suffix : α × State → β)
    (a b : Input) (old new : State) :
    resume stage suffix a b old new = suffix (run (stage b) new) := by
  unfold resume
  split
  · rename_i same
    subst b
    split
    · rename_i out hit
      rw [replay_sound _ _ _ _ hit]
    · rfl
  · rfl

-- A delimiter or EOF observation beyond the last consumed byte matters.
theorem lookahead_counterexample :
    ([65] : Input).take 1 = ([65, 66] : Input).take 1 ∧
    ([65] : Input)[1]? ≠ ([65, 66] : Input)[1]? := by decide

def initial : State := ⟨fun _ => 0, [40]⟩

-- Returning the type while leaving the corresponding arena slot untouched.
theorem typed_write_counterexample :
    (run (.write 5 2 (.done 2)) initial).2.cell 5 ≠ initial.cell 5 := by decide

-- Replacing the buffer with the cached term loses the current SMT prefix.
theorem term_counterexample :
    (run (.emit [120, 41] (.done true)) initial).2.smt ≠ [120, 41] := by decide

-- A prefix hit cannot authorize reusing the old verdict for a changed suffix.
def checkSuffix (r : Nat × State) : Bool := r.1 == r.2.cell 7

theorem suffix_counterexample :
    resume (fun _ => .read 5 .done) checkSuffix [] [] initial initial ≠
    resume (fun _ => .read 5 .done) checkSuffix [] [] initial (store initial 7 1) := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``prefix_sound, ``replay_sound, ``resume_sound, ``lookahead_counterexample,
    ``typed_write_counterexample, ``term_counterexample, ``suffix_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.FrontCache: audited {thms.length} theorems"

run_cmd auditAll

end Fire.FrontCache
