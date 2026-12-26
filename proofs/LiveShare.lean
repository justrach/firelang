import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveShare

-- One edit, with no reclamation or slot reuse. A lock-free exclusive
-- claim gives one writer ownership. An acquire that sees its release
-- sees the complete payload. These are assumptions about the C atomics.
-- Different probes need not observe the whole table at one instant.
structure Query where
  scope : List UInt8
  command : List UInt8
  logic : Nat
  budget : Nat
  dependencies : List UInt8
  deriving DecidableEq

-- The bucket selects candidates. Equality includes every remaining bit.
structure Digest where
  bucket : Nat
  rest : Nat
  deriving DecidableEq

inductive Verdict where
  | proved | refuted | gaveUp
  deriving DecidableEq

structure Entry where
  key : Digest
  answer : Verdict
  deriving DecidableEq

inductive Slot where
  | empty
  | writing (owner : Nat) (tentative : Entry)
  | ready (entry : Entry)
  deriving DecidableEq

variable (digest : Query → Digest) (valid : Query → Verdict → Prop)

-- The releasing worker has a truthful solver outcome for the actual
-- question. While it fills the payload the visible bytes may be arbitrary.
inductive Step : Slot → Slot → Prop where
  | claim (w : Nat) (e : Entry) : Step .empty (.writing w e)
  | write (w : Nat) (a b : Entry) : Step (.writing w a) (.writing w b)
  | publish (w : Nat) (q : Query) (v : Verdict) (solved : valid q v)
      (conclusive : v ≠ .gaveUp) :
      Step (.writing w ⟨digest q, v⟩) (.ready ⟨digest q, v⟩)

inductive Reachable : Slot → Prop where
  | start : Reachable .empty
  | next {s t : Slot} : Reachable s → Step digest valid s t → Reachable t

theorem ready_immutable (e : Entry) (t : Slot) :
    ¬ Step digest valid (.ready e) t := by
  intro h
  cases h

theorem publication_sound (e : Entry) (h : Reachable digest valid (.ready e)) :
    e.answer ≠ .gaveUp ∧ ∃ q, digest q = e.key ∧ valid q e.answer := by
  cases h with
  | next _ step =>
    cases step with
    | publish _ q _ solved conclusive => exact ⟨conclusive, q, rfl, solved⟩

theorem gaveUp_unpublished (k : Digest) :
    ¬ Reachable digest valid (.ready ⟨k, .gaveUp⟩) := by
  intro h
  exact (publication_sound digest valid _ h).1 rfl

def read (key : Digest) : Slot → Option Verdict
  | .ready e => if e.key = key ∧ e.answer ≠ .gaveUp then some e.answer else none
  | _ => none

theorem unfinished_miss (key : Digest) (w : Nat) (e : Entry) :
    read key .empty = none ∧ read key (.writing w e) = none := ⟨rfl, rfl⟩

-- The list contains only visited slots, ending at the first empty slot
-- or the probe limit. Stopping earlier can also only remove available hits.
def probe (key : Digest) : List Slot → Option Verdict
  | [] => none
  | s :: ss => (read key s).or (probe key ss)

-- This is a model of the existing cache contract. A full digest identifies
-- the proof obligation including logic, budget, scope and all dependencies.
-- It need not identify a unique spelling of generated names.
variable (complete : ∀ a b, digest a = digest b → ∀ v, valid a v → valid b v)

include complete in
theorem probe_sound (q : Query) (slots : List Slot) (v : Verdict)
    (reachable : ∀ s ∈ slots, Reachable digest valid s)
    (hit : probe (digest q) slots = some v) :
    v ≠ .gaveUp ∧ valid q v := by
  induction slots with
  | nil => contradiction
  | cons s ss ih =>
    rw [probe] at hit
    cases found : read (digest q) s with
    | none =>
      rw [found] at hit
      exact ih (fun t h => reachable t (List.mem_cons_of_mem _ h)) hit
    | some answer =>
      rw [found] at hit
      have eq : answer = v := Option.some.inj hit
      subst answer
      cases s with
      | empty | writing => contradiction
      | ready e =>
        obtain ⟨conclusive, a, key, solved⟩ :=
          publication_sound digest valid e (reachable _ (by simp))
        rw [read] at found
        split at found
        · rename_i ok
          have eq := Option.some.inj found
          exact eq ▸ And.intro conclusive (complete a q (key.trans ok.1) _ solved)
        · contradiction

-- Even an exact shared-table hit only answers the worker's question.
-- The parent compares its own question and applies its independent checks.
def accept (check : Verdict → Bool) (parent worker : Query) (v : Verdict) : Option Verdict :=
  if worker = parent ∧ check v then some v else none

include complete in
theorem parent_sound (parent worker : Query) (slots : List Slot) (check : Verdict → Bool)
    (reachable : ∀ s ∈ slots, Reachable digest valid s) (v : Verdict)
    (accepted : (probe (digest worker) slots).bind (accept check parent worker) = some v) :
    check v = true ∧ worker = parent ∧ v ≠ .gaveUp ∧ valid parent v := by
  cases h : probe (digest worker) slots with
  | none => rw [h] at accepted; contradiction
  | some a =>
    rw [h, Option.bind_some] at accepted
    unfold accept at accepted
    split at accepted
    · rename_i checks
      obtain ⟨rfl, allowed⟩ := checks
      cases accepted
      exact ⟨allowed, rfl, probe_sound digest valid complete _ _ _ reachable h⟩
    · contradiction

-- A tentative entry models the key and verdict a premature reader could
-- infer. In the implementation the verdict is the release word itself.
-- Even with the right key, an unfinished write cannot certify a proof.
theorem partial_counterexample (q : Query) (solved : valid q .refuted) :
    ∃ w e, Reachable digest valid (.writing w e) ∧ e.key = digest q ∧
      e.answer = .proved ∧ read (digest q) (.writing w e) = none ∧
      Reachable digest valid (.ready ⟨digest q, .refuted⟩) := by
  let e : Entry := ⟨digest q, .proved⟩
  have early : Reachable digest valid (.writing 1 e) := .next .start (.claim _ _)
  exact ⟨1, e, early, rfl, rfl, rfl,
         .next (.next early (.write _ _ _)) (.publish _ _ _ solved (by decide))⟩

private def bucketOnly (key : Digest) (e : Entry) : Option Verdict :=
  if e.key.bucket = key.bucket then some e.answer else none

theorem collision_counterexample :
    ∃ a b : Entry, a.answer ≠ b.answer ∧ a.key ≠ b.key ∧
      bucketOnly b.key a = some a.answer ∧ read b.key (.ready a) = none ∧
      probe b.key [.ready a, .ready b] = some b.answer := by
  exact ⟨⟨⟨3, 1⟩, .proved⟩, ⟨⟨3, 2⟩, .refuted⟩, by decide⟩

-- The same textual command can have a different budget in the parent.
-- Even with an approving auxiliary check the worker cannot bypass replay.
theorem parent_counterexample :
    ∃ p w : Query, p.command = w.command ∧ p.budget ≠ w.budget ∧
      accept (fun _ => true) p w .proved = none := by
  exact ⟨⟨[], [1], 1, 20000, []⟩, ⟨[], [1], 1, 300000, []⟩, by decide⟩

run_cmd do
  for name in [``ready_immutable, ``publication_sound, ``gaveUp_unpublished,
               ``unfinished_miss, ``probe_sound, ``parent_sound, ``partial_counterexample,
               ``collision_counterexample, ``parent_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveShare
