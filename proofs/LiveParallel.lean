import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveParallel

-- Model the first cache miss in wAsk. Zero denotes an inactive context or
-- recorder. The pending count is cleared even if a fork cannot be attempted.
structure State where
  pending : Nat
  integer : Nat
  bitvector : Nat
  recording : Nat

def attempt (s : State) (miss : Bool) : Bool × State :=
  if miss ∧ s.pending ≠ 0 then
    (decide (s.integer = 0 ∧ s.bitvector = 0 ∧ s.recording = 0), {s with pending := 0})
  else (false, s)

theorem snapshot_safe (s : State) (miss : Bool)
    (fired : (attempt s miss).1 = true) :
    miss = true ∧ s.pending ≠ 0 ∧ s.integer = 0 ∧ s.bitvector = 0 ∧
    s.recording = 0 ∧ (attempt s miss).2.pending = 0 := by
  unfold attempt at *
  split <;> simp_all

-- Even after a rejected attempt or a failed fork there can be no retry on
-- a later miss, whatever solver handles the parent acquired in between.
theorem disarmed_after_miss (s next : State) (miss : Bool)
    (same : next.pending = (attempt s true).2.pending) :
    (attempt next miss).1 = false := by
  have clear : (attempt s true).2.pending = 0 := by
    unfold attempt
    split <;> simp_all
  simp [attempt, same.trans clear]

theorem pending_alone_unsafe :
    ∃ s : State, s.pending ≠ 0 ∧ s.bitvector ≠ 0 ∧ (attempt s true).1 = false :=
  ⟨⟨4, 0, 1, 0⟩, by decide⟩

-- The waiting worker resumes in the middle of 'snapshot'. The parent
-- dispatches at 'current', after enough outstanding misses. The first
-- word is a wakeup, so a real claim must be at least current + 1.
theorem disjoint_claim (snapshot current claim : Nat)
    (progress : snapshot ≤ current) (assigned : current + 1 ≤ claim) :
    snapshot < claim ∧ current < claim := by
  omega

-- Model the first replay after dispatch, before wFind has certified any
-- shared bytes. A speculative replay of the interrupted declaration may
-- have produced a different definition. Compare the entire context again.
-- The mode includes solver kind and budget. Scope includes command bytes.
structure Query where
  context : List UInt8
  scope : List UInt8
  mode : Nat
  deriving DecidableEq

def replay {α : Type} (solve : Query → α) (mainQuery : Query) :
    Option (Query × α) → α
  | none => solve mainQuery
  | some (q, answer) => if q = mainQuery then answer else solve mainQuery

theorem resume_sound {α : Type} (solve : Query → α) (valid : Query → α → Prop)
    (localValid : ∀ q, valid q (solve q)) (q : Query) (report : Option (Query × α))
    (workerValid : ∀ r a, report = some (r, a) → valid r a) :
    valid q (replay solve q report) := by
  cases report with
  | none => exact localValid q
  | some pair =>
    obtain ⟨r, a⟩ := pair
    rw [replay]
    split
    · rename_i eq
      exact eq ▸ workerValid r a rfl
    · exact localValid q

-- A common snapshot, equal text length and identical command still allow
-- opposite results if one byte after the snapshot was emitted differently.
theorem shared_origin_insufficient :
    ∃ q r : Query, q.context.take 2 = r.context.take 2 ∧
      q.context.length = r.context.length ∧ q.scope = r.scope ∧ q.mode = r.mode ∧
      r.context[2]? = some 1 ∧ q.context[2]? = some 0 ∧
      replay (fun x => x.context[2]?) q (some (r, some 1)) = some 0 :=
  ⟨⟨[1,2,0], [3], 154⟩, ⟨[1,2,1], [3], 154⟩, by decide⟩

run_cmd do
  for name in [``snapshot_safe, ``disarmed_after_miss, ``pending_alone_unsafe,
               ``disjoint_claim, ``resume_sound, ``shared_origin_insufficient] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveParallel
