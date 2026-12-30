import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveLayout

abbrev Word := Fin (2^64)
-- The memory view is indexed by the starting byte address of each word.
abbrev Memory := Nat → Word
def small : Nat := 8388608
def large : Nat := 33554432
def capacity (mode : Word) : Nat :=
  if mode.val = 1 ∨ mode.val = 3 then large else small

inductive Access where
  | read
  | write (value : Word)

inductive Route where
  | fast | extended | reject
  deriving DecidableEq

def index (base : Word) (offset : Nat) := (base.val + offset) % 2^64

-- The fast write test uses unsigned subtraction. Its zero case wraps.
def fast (op : Access) (i : Nat) : Bool :=
  match op with
  | .read => decide (i < small)
  | .write _ => decide ((i + (2^64 - 1)) % 2^64 < small - 1)

def route (op : Access) (mode : Word) (i : Nat) : Route :=
  if fast op i then .fast
  else if i < large ∧ (mode.val = 1 ∨ mode.val = 3) ∧ i ≠ 0 then .extended
  else .reject

-- Same tests, in source order, as ce and put.
def denied (op : Access) (mode : Word) (i : Nat) : Bool :=
  let outside := decide (small ≤ i ∧ capacity mode ≤ i)
  match op with
  | .read => outside
  | .write _ => decide (i = 0) || outside

theorem wrap_write (i : Nat) (x : Word) (h : i < 2^64) :
    fast (.write x) i = true ↔ 0 < i ∧ i < small := by
  unfold fast
  simp only
  rw [decide_eq_true_iff]
  unfold small
  by_cases z : i = 0
  · subst i
    decide
  · have t : i + (2^64 - 1) = i - 1 + 2^64 := by omega
    rw [t, Nat.add_mod_right, Nat.mod_eq_of_lt (by omega)]
    omega

theorem rejection (op : Access) (mode : Word) (i : Nat) (h : i < 2^64) :
    route op mode i = .reject ↔ denied op mode i = true := by
  cases op with
  | read =>
    unfold route fast denied capacity
    simp only
    simp only [decide_eq_true_iff]
    unfold small large
    repeat' split
    all_goals simp <;> omega
  | write x =>
    have wr := wrap_write i x h
    simp only [route, denied, capacity, wr, Bool.or_eq_true]
    simp only [decide_eq_true_iff]
    unfold small large
    repeat' split
    all_goals simp <;> omega

theorem accepted_range (op : Access) (mode : Word) (i : Nat) (h : i < 2^64)
    (ok : route op mode i ≠ .reject) :
    i < capacity mode ∧ 8*i + 8 ≤ 8 * capacity mode ∧ i < 2^63 := by
  rw [ne_eq, rejection op mode i h] at ok
  have lo : small ≤ capacity mode := by unfold capacity; split <;> decide
  have hi : capacity mode ≤ large := by unfold capacity; split <;> decide
  unfold large at hi
  cases op <;> simp [denied] at ok <;> omega

def addr (root i : Nat) := (root + (8*i) % 2^64) % 2^64
def gep (root i : Nat) := (root + 8*i) % 2^64

theorem word_stride (root i : Nat) : gep root i = addr root i := by
  exact (Nat.add_mod_mod root (8*i) (2^64)).symm

theorem allocation (root : Nat) (op : Access) (mode : Word) (i : Nat)
    (h : i < 2^64) (ok : route op mode i ≠ .reject)
    (room : root + 8 * capacity mode ≤ 2^64) :
    gep root i = root + 8*i ∧ gep root i + 8 ≤ root + 8 * capacity mode := by
  have bounds := accepted_range op mode i h ok
  unfold gep
  rw [Nat.mod_eq_of_lt (by omega)]
  omega

inductive Fault where
  | invalidRead | invalidWrite
  deriving DecidableEq

def message : Access → Fault
  | .read => .invalidRead
  | .write _ => .invalidWrite

-- Keep both return value and final state. A failure carries the complete
-- state at the point at which the original diagnostic starts.
inductive Result where
  | success (value : Word) (mem : Memory)
  | failed (problem : Fault) (mem : Memory)

def touch (m : Memory) (op : Access) (a : Nat) : Result :=
  match op with
  | .read => .success (m a) m
  | .write x => .success x (fun p => if p = a then x else m p)

def original (root : Nat) (m : Memory) (op : Access) (i : Nat) : Result :=
  if denied op (m (addr root 4)) i then .failed (message op) m
  else touch m op (addr root i)

-- The two successful branches join before performing the operation.
-- The reject branch delegates with the original state and operands.
def joined (typed : Bool) (root : Nat) (m : Memory) (op : Access) (i : Nat) : Result :=
  if route op (m (addr root 4)) i = .reject then original root m op i
  else touch m op (if typed then gep root i else addr root i)

theorem common_access (typed : Bool) (root : Nat) (m : Memory) (op : Access)
    (i : Nat) (h : i < 2^64) :
    joined typed root m op i = original root m op i := by
  unfold joined
  simp only [rejection op _ i h, word_stride, ite_self]
  split
  · rfl
  · rename_i ok
    simp [original, ok]

theorem rejected_diagnostic (typed : Bool) (root : Nat) (m : Memory) (op : Access)
    (i : Nat) (h : i < 2^64) (bad : route op (m (addr root 4)) i = .reject) :
    joined typed root m op i = .failed (message op) m := by
  rw [common_access _ _ _ _ _ h]
  simp [original, (rejection op _ i h).mp bad]


-- Before the join, the generated control flow has at most one metadata
-- read. Neither the fast path nor a rejected zero store consults cell 4.
inductive Probe where
  | bypass | rejectZero | readMode
  deriving DecidableEq

def probe (op : Access) (i : Nat) : Probe :=
  if fast op i then .bypass else
    match op with
    | .read => .readMode
    | .write _ => if i = 0 then .rejectZero else .readMode

theorem mode_probe (op : Access) (i : Nat) (h : i < 2^64) :
    probe op i = .readMode ↔ small ≤ i := by
  cases op with
  | read =>
    unfold probe fast
    simp only
    simp only [decide_eq_true_iff]
    split <;> simp <;> omega
  | write x =>
    simp only [probe, wrap_write i x h]
    unfold small
    repeat' split
    all_goals simp <;> omega

theorem separate_metadata (op : Access) (i : Nat) (h : i < 2^64)
    (observed : probe op i = .readMode) : i ≠ 4 := by
  have lower := (mode_probe op i h).mp observed
  unfold small at lower
  omega

def checkedRoute (root : Nat) (m : Memory) (op : Access) (i : Nat) : Route :=
  match probe op i with
  | .bypass => .fast
  | .rejectZero => .reject
  | .readMode =>
    let mode := m (gep root 4)
    if (mode.val = 1 ∨ mode.val = 3) ∧ i < large then .extended else .reject

theorem guard_equivalence (root : Nat) (m : Memory) (op : Access)
    (i : Nat) (h : i < 2^64) :
    checkedRoute root m op i = route op (m (addr root 4)) i := by
  by_cases hot : fast op i = true
  · simp [checkedRoute, probe, route, hot]
  · by_cases z : i = 0
    · subst i
      cases op with
      | read => exact absurd (by decide : fast .read 0 = true) hot
      | write x => simp [checkedRoute, probe, route, hot]
    · have high : probe op i = .readMode := by
        cases op <;> simp [probe, hot, z]
      simp [checkedRoute, high, word_stride, route, hot, z, and_comm]

-- A return from the rejected helper would trap. Model that outcome by
-- none and an ordinary diagnostic (including its state) by some.
def checkedReject (answer : Result) : Option Result :=
  match answer with
  | .success _ _ => none
  | .failed f m => some (.failed f m)

def compiled (typed : Bool) (root : Nat) (m : Memory) (op : Access) (i : Nat) :
    Option Result :=
  if checkedRoute root m op i = .reject then checkedReject (original root m op i)
  else some (touch m op (if typed then gep root i else addr root i))

theorem trap_unreachable (typed : Bool) (root : Nat) (m : Memory)
    (op : Access) (i : Nat) (h : i < 2^64) :
    compiled typed root m op i = some (original root m op i) := by
  unfold compiled
  rw [guard_equivalence root m op i h]
  split
  · rename_i stop
    have reject := (rejection _ _ _ h).mp stop
    simp [original, reject, checkedReject]
  · rename_i proceed
    have valid := mt (rejection _ _ _ h).mpr proceed
    simp [original, valid, word_stride]

-- A successful store must update only that word and return the original
-- value. A successful read leaves every word intact.
theorem store_result (typed : Bool) (root : Nat) (m : Memory) (x : Word)
    (i : Nat) (h : i < 2^64) (ok : route (.write x) (m (addr root 4)) i ≠ .reject) :
    joined typed root m (.write x) i =
      .success x (fun p => if p = addr root i then x else m p) := by
  rw [common_access _ _ _ _ _ h, original, ite_eq_right (mt (rejection _ _ _ h).mpr ok)]
  rfl

theorem read_result (typed : Bool) (root : Nat) (m : Memory)
    (i : Nat) (h : i < 2^64) (ok : route .read (m (addr root 4)) i ≠ .reject) :
    joined typed root m .read i = .success (m (addr root i)) m := by
  rw [common_access _ _ _ _ _ h, original, ite_eq_right (mt (rejection _ _ _ h).mpr ok)]
  rfl

-- Operand evaluation can mutate memory or fail. Model ce, po and the
-- field helpers by a read with the appropriate offset. Cl and On use
-- a write with a constant value expression. Both entry routines and
-- unrelated calls retain the original behavior.
abbrev Expr := Memory → Result
inductive Call where
  | load (base : Expr) (offset : Nat)
  | store (base value : Expr)
  | unchanged (run : Expr)

def bind (out : Result) (k : Word → Memory → Result) : Result :=
  match out with
  | .failed f m => .failed f m
  | .success x m => k x m

abbrev Handler := Memory → Access → Nat → Result

def execute (handle : Handler) (m : Memory) : Call → Result
  | .load base off => bind (base m) fun b m₁ =>
      handle m₁ .read (index b off)
  | .store base value => bind (base m) fun b m₁ =>
      bind (value m₁) fun v m₂ => handle m₂ (.write v) b.val
  | .unchanged run => run m

theorem ordered_operands (typed : Bool) (root : Nat) (m : Memory) (c : Call) :
    execute (joined typed root) m c = execute (original root) m c := by
  cases c with
  | load base off =>
    simp only [execute]
    cases base m with
    | failed => simp only [bind]
    | success b m₁ =>
      exact common_access _ _ _ _ _ (Nat.mod_lt (b.val + off) (by decide : 0 < 2^64))
  | store base value =>
    simp only [execute]
    cases base m with
    | failed => simp only [bind]
    | success b m₁ =>
      simp only [bind]
      cases value m₁ with
      | failed => rfl
      | success => exact common_access _ _ _ _ _ b.isLt
  | unchanged => rfl

-- Sequence arbitrary calls, including updates to the mode word. An error
-- stops the sequence. Each successful call sees the preceding final state.
def run (handle : Handler) : List Call → Result → Result
  | [], s => s
  | c :: cs, s => bind s fun _ m => run handle cs (execute handle m c)

theorem refinement (typed : Bool) (root : Nat) (cs : List Call) (s : Result) :
    run (joined typed root) cs s = run (original root) cs s := by
  induction cs generalizing s with
  | nil => rfl
  | cons c cs ih =>
    cases s <;> simp only [run, bind, ordered_operands, ih]

-- These cases distinguish legal extended mode from an unconditional
-- small cutoff and cover both sides of each boundary.
theorem endpoints :
    route .read 0 8388607 = .fast ∧
    route .read 0 8388608 = .reject ∧
    route .read 1 8388608 = .extended ∧
    route (.write 9) 3 33554431 = .extended ∧
    route (.write 9) 3 33554432 = .reject ∧
    route .read 2 8388608 = .reject := by decide

theorem zero_counterexample :
    route .read 1 0 = .fast ∧ route (.write 1) 1 0 = .reject ∧
    route (.write 0) 0 0 = .reject := by decide

theorem field_counterexample :
    route .read 0 8388607 = .fast ∧
    route .read 0 (index 8388607 1) = .reject ∧
    route .read 0 (2^64 - 1) = .reject ∧
    index ⟨2^64 - 1, by decide⟩ 1 = 0 ∧
    route .read 0 (index ⟨2^64 - 1, by decide⟩ 1) = .fast := by decide

def constant (x : Word) : Expr := fun m => .success x m
def clearMode : Expr := fun m => .success 9 (fun p => if p = 32 then 0 else m p)
def extendedMem : Memory := fun _ => 1

theorem mode_counterexample :
    route (.write 9) (extendedMem (addr 0 4)) 8388608 = .extended ∧
    execute (joined true 0) extendedMem (.store (constant 8388608) clearMode) =
      .failed .invalidWrite (fun p => if p = 32 then 0 else extendedMem p) := by
  exact ⟨by decide, rfl⟩

-- Replaying an effectful value on the slow path would increment twice.
def bump : Expr := fun m =>
  let n := m 64 + 1
  .success n (fun p => if p = 64 then n else m p)

def returned : Result → Option Word
  | .success v _ => some v
  | .failed _ _ => none

theorem double_eval_counterexample :
    let body := Call.store (constant 8388608) bump
    route (.write 2) 1 8388608 = .extended ∧
    returned (execute (joined true 0) extendedMem body) = some 2 ∧
    returned (bind (bump extendedMem) fun _ m => execute (joined true 0) m body) = some 3 := by
  decide

run_cmd do
  let thms := [``wrap_write, ``rejection, ``accepted_range, ``word_stride, ``allocation,
    ``common_access, ``rejected_diagnostic, ``mode_probe, ``separate_metadata,
    ``guard_equivalence, ``trap_unreachable, ``store_result, ``read_result, ``ordered_operands,
    ``refinement, ``endpoints, ``zero_counterexample, ``field_counterexample,
    ``mode_counterexample, ``double_eval_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveLayout: audited {thms.length} theorems"

end Fire.LiveLayout
