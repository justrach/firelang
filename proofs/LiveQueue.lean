import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveQueue

-- Each slot names one immutable job. The scope contains the complete
-- command. Context and scope are distinct even when their concatenation
-- could be parsed in multiple ways. Mode 154 selects BV at a fixed budget.
-- All other modes are integer budgets. Work scheduling flags are not inputs
-- to the meaning of a query.
abbrev Bytes := List UInt8

@[ext] structure Query where
  context : Bytes
  scope : Bytes
  mode : Nat
  deriving DecidableEq

def bv (q : Query) : Query := {q with mode := 154}
def budget (q : Query) : Nat := if q.mode = 154 then 12000000 else q.mode

-- Decoded answers, before adding one to distinguish a hit from a miss.
-- An inconclusive integer answer is usable, an inconclusive BV answer is not.
abbrev conclusive (d : Nat) := d = 1 ∨ d = 2
abbrev usable (q : Query) (d : Nat) :=
  (q.mode = 154 ∧ conclusive d) ∨ (q.mode ≠ 154 ∧ (d = 0 ∨ d = 1))

structure Packet where
  key : Query
  answer : Nat
  extra : Nat
  deriving DecidableEq

-- qsignal puts the row ID in the high bits and the two answers in
-- distinct two-bit fields. The primary field reserves zero for a miss.
def wire (slot answer extra : Nat) : Nat := 16 * slot + 4 * extra + (answer + 1)

theorem wire_roundtrip {slot answer extra : Nat}
    (issued : slot < 8192) (primaryOK : answer ≤ 2) (extraOK : extra ≤ 2) :
    let word := wire slot answer extra
    word < 4294967296 ∧ word / 16 = slot ∧ word % 4 ≠ 0 ∧
      word % 4 - 1 = answer ∧ word / 4 % 4 = extra := by
  unfold wire
  omega

-- Bound describes the provenance of real answers, including exact inherited
-- cache hits. It may admit different results from different solver processes.
-- This model proves query binding, without any solver correctness claim.
abbrev Bound := Query → Nat → Prop
abbrev Resolve := Query → Nat

def genuine (bound : Bound) (p : Packet) : Prop :=
  bound p.key p.answer ∧ (p.extra ≠ 0 →
    p.key.mode = 300000 ∧ p.answer = 0 ∧ bound (bv p.key) p.extra)

-- Model one completed job. Lost jobs are misses. A path-sensitive question
-- is answered by the producer's own solver. On dispatch, only the private
-- traversal uses predict. An independent solver supplies both real answers.
def schedule (dispatch : Bool) (producer worker predict : Resolve) (q : Query) :
    Nat × Packet :=
  if dispatch then
    let v := worker q
    let extra := if q.mode = 300000 ∧ v = 0 then worker (bv q) else 0
    (predict q, ⟨q, v, extra⟩)
  else (producer q, ⟨q, producer q, 0⟩)

theorem prediction_private (dispatch : Bool) (producer worker a b : Resolve) (q : Query) :
    (schedule dispatch producer worker a q).2 = (schedule dispatch producer worker b q).2 := by
  cases dispatch <;> rfl

theorem scheduled_genuine (bound : Bound) (dispatch : Bool) (producer worker predict : Resolve)
    (producerOK : ∀ q, bound q (producer q)) (workerOK : ∀ q, bound q (worker q)) (q : Query) :
    genuine bound (schedule dispatch producer worker predict q).2 := by
  cases dispatch
  · exact ⟨producerOK q, fun nz => False.elim (nz rfl)⟩
  · refine ⟨workerOK q, ?_⟩
    by_cases h : q.mode = 300000 ∧ worker q = 0
    · simp [schedule, h.1, h.2, workerOK]
    · simp [schedule, h]

-- Different packets may have different resolvers and speculative walks.
-- A completed slot must come from a scheduled job, never an arbitrary
-- payload chosen by the producer.
inductive Issued (bound : Bound) : Packet → Prop where
  | completed (dispatch : Bool) (producer worker predict : Resolve) (q : Query)
      (producerOK : ∀ x, bound x (producer x)) (workerOK : ∀ x, bound x (worker x)) :
      Issued bound (schedule dispatch producer worker predict q).2

theorem issued_genuine {bound : Bound} {p : Packet} (source : Issued bound p) :
    genuine bound p := by
  cases source with
  | completed dispatch producer worker predict q producerOK workerOK =>
    exact scheduled_genuine bound dispatch producer worker predict producerOK workerOK q

-- The first k bytes have already been compared. Before any checks k = 0.
def verified (k : Nat) (a b : Bytes) : Prop :=
  k ≤ a.length ∧ k ≤ b.length ∧ a.take k = b.take k

theorem initially_verified (a b : Bytes) : verified 0 a b := by simp [verified]

-- A solver in the pool may skip any number of intermediate rows. Copying
-- just the suffix reconstructs the complete context on its next job.
theorem worker_restore (previous delta : Bytes) :
    previous ++ (previous ++ delta).drop previous.length = previous ++ delta := by simp

theorem append_verified {k : Nat} {a b : Bytes} (old : verified k a b) (x y : Bytes) :
    verified k (a ++ x) (b ++ y) := by
  obtain ⟨ka, kb, same⟩ := old
  refine ⟨?_, ?_, ?_⟩
  · simp only [List.length_append]; omega
  · simp only [List.length_append]; omega
  · rw [List.take_append_of_le_length ka, List.take_append_of_le_length kb, same]

theorem suffix_complete {k : Nat} {a b : Bytes} (old : verified k a b)
    (suffix : a.drop k = b.drop k) : a = b := by
  calc
    a = a.take k ++ a.drop k := (List.take_append_drop k a).symm
    _ = b.take k ++ b.drop k := by rw [old.2.2, suffix]
    _ = b := List.take_append_drop k b

abbrev sameShape (a b : Query) :=
  a.context.length = b.context.length ∧ a.scope.length = b.scope.length ∧ a.scope = b.scope

def primary (k : Nat) (q : Query) (p : Packet) : Option Nat :=
  if sameShape q p.key ∧ q.mode = p.key.mode ∧ q.context.drop k = p.key.context.drop k ∧
      usable q p.answer then some p.answer else none

theorem primary_exact {k d : Nat} {q : Query} {p : Packet}
    (old : verified k q.context p.key.context) (hit : primary k q p = some d) :
    q = p.key ∧ d = p.answer ∧ usable q d := by
  unfold primary at hit
  split at hit
  · rename_i guards
    obtain ⟨⟨_, _, scope⟩, mode, suffix, ok⟩ := guards
    cases Option.some.inj hit
    exact ⟨Query.ext (suffix_complete old suffix) scope mode, rfl, ok⟩
  · contradiction

-- qu.length advances after memcmp even if the eventual reply is invalid.
-- This invariant needs no successful answer. A longer parent or worker
-- trace may diverge while the old length remains safe to reuse.
theorem advance_verified {k : Nat} {q : Query} {p : Packet}
    (old : verified k q.context p.key.context)
    (suffix : q.context.drop k = p.key.context.drop k) (a b : Bytes) :
    verified q.context.length (q.context ++ a) (p.key.context ++ b) := by
  rw [suffix_complete old suffix]
  exact append_verified (by simp [verified]) a b

-- The follow slot is single-use. The only way to arm it is an actual
-- accepted, failed mandatory integer query on this same immutable packet.
-- No second prefix comparison is needed at the same length.
def companion (q : Query) (p : Packet) : Option Nat :=
  if q.mode = 154 ∧ p.key.mode = 300000 ∧ sameShape q p.key ∧ conclusive p.extra
  then some p.extra else none

theorem companion_exact {k d : Nat} {prev q : Query} {p : Packet}
    (old : verified k prev.context p.key.context)
    (armed : primary k prev p = some 0)
    (stable : ∃ tail, q.context = prev.context ++ tail)
    (hit : companion q p = some d) :
    prev = p.key ∧ prev.mode = 300000 ∧ p.answer = 0 ∧ q = bv p.key ∧
      budget q = 12000000 ∧ d = p.extra ∧ conclusive d := by
  obtain ⟨key, failed, _⟩ := primary_exact old armed
  obtain ⟨tail, ext⟩ := stable
  rw [key] at ext ⊢
  unfold companion at hit
  split at hit
  · rename_i guards
    obtain ⟨mode, mandatory, ⟨len, _, scope⟩, valid⟩ := guards
    rw [ext, List.length_append] at len
    have empty : tail = [] := List.length_eq_zero_iff.mp (by omega)
    rw [empty, List.append_nil] at ext
    cases Option.some.inj hit
    exact ⟨rfl, mandatory, failed.symm, Query.ext ext scope mode, by simp [budget, mode], rfl, valid⟩
  · contradiction

-- The parent may select an arbitrary completed packet. No ordering or
-- agreement of speculative walks is required. Assume faithful row IDs,
-- immutable bytes after release/acquire, and append-only parent prefixes.
-- A timeout, rejected job, pipe failure or exhausted queue gives a miss.
inductive Choice where
  | miss
  | row (k : Nat) (p : Packet)
  | follow (k : Nat) (p : Packet) (previous : Query)

-- Follow is cleared at the next well-formed queue lookup. Only a fresh
-- primary hit can install a new slot. A cache-only lookup bypasses the queue.
def arm (q : Query) : Choice → Option Packet
  | .row k p => if q.mode = 300000 ∧ primary k q p = some 0 then some p else none
  | _ => none

theorem follow_once (prev now : Query) (k : Nat) (p : Packet) :
    (arm prev (.row k p) = some p ↔ prev.mode = 300000 ∧ primary k prev p = some 0) ∧
    arm now (.follow k p prev) = none := by
  simp [arm]

def eligible (bound : Bound) (q : Query) : Choice → Prop
  | .miss => True
  | .row k p => Issued bound p ∧ verified k q.context p.key.context
  | .follow k p prev => Issued bound p ∧ verified k prev.context p.key.context ∧
      arm prev (.row k p) = some p ∧
      ∃ tail, q.context = prev.context ++ tail

def find (q : Query) : Choice → Option Nat
  | .miss => none
  | .row k p => primary k q p
  | .follow _ p _ => companion q p

theorem answer_bound {bound : Bound} {q : Query} {choice : Choice} {d : Nat}
    (provenance : eligible bound q choice) (hit : find q choice = some d) :
    bound q d ∧ usable q d := by
  cases choice with
  | miss => contradiction
  | row k p =>
    obtain ⟨source, old⟩ := provenance
    have real := issued_genuine source
    obtain ⟨key, answer, ok⟩ := primary_exact old hit
    exact ⟨by rw [key, answer]; exact real.1, ok⟩
  | follow k p prev =>
    obtain ⟨source, old, armed, stable⟩ := provenance
    have real := issued_genuine source
    have failed := ((follow_once prev q k p).1.mp armed).2
    obtain ⟨_, _, _, key, _, answer, ok⟩ := companion_exact old failed stable hit
    have nz : p.extra ≠ 0 := by unfold conclusive at ok; omega
    exact ⟨by rw [key, answer]; exact (real.2 nz).2.2, Or.inl ⟨by rw [key]; rfl, ok⟩⟩

def replay (main : Resolve) (q : Query) (choice : Choice) : Nat :=
  (find q choice).getD (main q)

theorem replay_sound (bound : Bound) (main : Resolve) (q : Query) (choice : Choice)
    (mainOK : ∀ x, bound x (main x)) (provenance : eligible bound q choice) :
    bound q (replay main q choice) := by
  unfold replay
  cases hit : find q choice with
  | none => exact mainOK q
  | some d => exact (answer_bound provenance hit).1

-- In particular, the only way to return an inconclusive BV verdict is to
-- run the parent's own resolver. This covers primary and attached answers.
theorem bv_or_retry (bound : Bound) (main : Resolve) (q : Query) (choice : Choice)
    (isBV : q.mode = 154) (provenance : eligible bound q choice) :
    conclusive (replay main q choice) ∨ replay main q choice = main q := by
  unfold replay
  cases hit : find q choice with
  | none => exact Or.inr rfl
  | some d =>
    have ok := (answer_bound provenance hit).2
    exact Or.inl (by simpa [usable, isBV] using ok)

def sample : Query := ⟨[1, 2], [7, 8], 300000⟩
def packet : Packet := ⟨sample, 0, 2⟩

-- A genuine worker can deliver a useful BV companion even when the
-- producer predicted integer success. The parent's fallback is unused.
def exampleWorker (q : Query) : Nat := if q.mode = 154 then 2 else 0

theorem companion_used :
    let choice := Choice.follow 1 packet sample
    eligible (fun q d => d = exampleWorker q) (bv sample) choice ∧
    replay (fun _ => 0) (bv sample) choice = 2 := by
  refine ⟨⟨?_, ?_, by decide, ⟨[], rfl⟩⟩, by decide⟩
  · exact Issued.completed true exampleWorker exampleWorker (fun _ => 1) sample
      (fun _ => rfl) (fun _ => rfl)
  · unfold verified
    decide

-- Mutating already checked bytes invalidates the cursor. A complete check
-- detects the change even though the suffix and all lengths still match.
theorem mutation_counterexample :
    let changed := {sample with context := [3, 2]}
    primary 1 changed packet = some 0 ∧ primary 0 changed packet = none ∧
    ¬ verified 1 changed.context sample.context := by
  unfold verified
  decide

theorem budget_counterexample :
    let cheap := {sample with mode := 20000}
    sameShape cheap sample ∧ cheap.context = sample.context ∧ budget cheap ≠ budget sample ∧
    primary 0 cheap packet = none := by decide

-- Both logics can have a raw answer of one. An integer success cannot
-- supply a BV verdict or arm an attached answer.
theorem logic_counterexample :
    let solved : Packet := ⟨sample, 1, 0⟩
    usable (bv sample) solved.answer ∧ primary 0 sample solved = some 1 ∧
    primary 0 (bv sample) solved = none ∧ arm sample (.row 0 solved) = none := by decide

-- Concatenating the key without its scope boundary loses information.
theorem boundary_counterexample :
    let changed : Query := ⟨[1], [2, 7, 8], 300000⟩
    changed.context ++ changed.scope = sample.context ++ sample.scope ∧
    primary 0 changed packet = none ∧ companion (bv changed) packet = none := by decide

theorem scope_counterexample :
    let other := {bv sample with scope := [7, 9]}
    other.scope.length = sample.scope.length ∧ primary 0 sample packet = some 0 ∧
    companion (bv sample) packet = some 2 ∧ companion other packet = none := by decide

theorem inconclusive_counterexample :
    let q := bv sample
    primary 0 q ⟨q, 0, 0⟩ = none ∧ companion q {packet with extra := 0} = none ∧
    companion q {packet with extra := 3} = none ∧
    replay (fun _ => 1) q (.follow 0 {packet with extra := 0} sample) = 1 := by decide

theorem prediction_counterexample :
    let job := schedule true (fun _ => 1) (fun _ => 0) (fun _ => 1) sample
    job.1 = 1 ∧ primary 0 sample job.2 = some 0 ∧
    primary 0 sample {job.2 with answer := job.1} = some 1 := by decide

run_cmd do
  let thms := [``wire_roundtrip, ``prediction_private, ``scheduled_genuine, ``issued_genuine,
    ``initially_verified, ``worker_restore,
    ``append_verified, ``suffix_complete, ``primary_exact, ``advance_verified, ``companion_exact,
    ``follow_once, ``answer_bound, ``replay_sound, ``companion_used,
    ``mutation_counterexample, ``budget_counterexample, ``logic_counterexample,
    ``bv_or_retry, ``boundary_counterexample, ``scope_counterexample,
    ``inconclusive_counterexample, ``prediction_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveQueue: audited {thms.length} theorems"

end Fire.LiveQueue
