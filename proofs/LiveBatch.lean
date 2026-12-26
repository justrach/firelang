import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveBatch

-- After a warm request misses both stores, every process advances its own
-- ordinal. The pipe distributes claims 1 through 256. The proofs below
-- require neither equal ordinals nor identical control flow across processes.
def group (stride ordinal : Nat) : Nat := min 256 (1 + ordinal / stride)

theorem bounded (stride n : Nat) : 1 ≤ group stride n ∧ group stride n ≤ 256 := by
  have nonnegative := Nat.zero_le (n / stride)
  unfold group
  omega

theorem monotone {n m : Nat} (stride : Nat) (h : n ≤ m) :
    group stride n ≤ group stride m := by
  have step := Nat.div_le_div_right (c := stride) h
  unfold group
  omega

-- Every group occupies a contiguous interval. No step skips a claim.
theorem contiguous (stride n : Nat) :
    group stride (n + 1) = group stride n ∨ group stride (n + 1) = group stride n + 1 := by
  have step := Nat.succ_div (a := n) (b := stride)
  unfold group
  split at step <;> omega

theorem tail_group {stride : Nat} (positive : 0 < stride) (n : Nat) :
    group stride n = 256 ↔ 255 * stride ≤ n := by
  have cutoff : 255 ≤ n / stride ↔ 255 * stride ≤ n := Nat.le_div_iff_mul_le positive
  unfold group
  omega

theorem stride_one_tail (n : Nat) : group 1 n = 256 ↔ 255 ≤ n := by
  simpa using tail_group (stride := 1) (by decide) n

inductive Logic where
  | integer
  | bitVector
  deriving DecidableEq

-- This is the effective key after verifying both the already checked part
-- of the prefix and the remaining bytes. Includes the actual solver budget.
structure Query where
  context : List UInt8
  scope : List UInt8
  command : List UInt8
  logic : Logic
  budget : Nat
  deriving DecidableEq

-- prior counts preceding integer misses in this worker's own walk. A
-- fallback is still in the group of its integer check. Group zero means
-- there has not yet been an integer miss. Declarations have no effect.
def advance (prior : Nat) (logic : Logic) (ramHit : Bool) : Nat :=
  if logic = .integer ∧ ramHit = false then prior + 1 else prior

def active (stride count : Nat) : Nat :=
  if count = 0 then 0 else group stride (count - 1)

theorem dispatch (stride n : Nat) :
    active stride (advance n .integer false) = group stride n ∧
    (∀ logic, advance n logic true = n) ∧ (∀ hit, advance n .bitVector hit = n) := by
  simp [active, advance]

-- A physical counter can freeze once group 256 is active, even when the
-- conceptual count would continue to grow through later declarations.
theorem freeze {stride n m : Nat} (last : active stride n = 256) (later : n ≤ m) :
    active stride m = active stride n := by
  have step := monotone (n := n - 1) (m := m - 1) stride (by omega)
  have bound := (bounded stride (m - 1)).2
  unfold active at *
  split at last <;> split <;> omega

def tick (stride n : Nat) (logic : Logic) (hit : Bool) : Nat :=
  if active stride n = 256 then n else advance n logic hit

theorem tick_sound (stride n : Nat) (logic : Logic) (hit : Bool) :
    n ≤ tick stride n logic hit ∧ tick stride n logic hit ≤ n + 1 ∧
    active stride (tick stride n logic hit) = active stride (advance n logic hit) := by
  have bounds : n ≤ advance n logic hit ∧ advance n logic hit ≤ n + 1 := by
    unfold advance
    split <;> omega
  unfold tick
  split
  · rename_i last
    exact ⟨Nat.le_refl _, Nat.le_succ _, (freeze last bounds.1).symm⟩
  · exact ⟨bounds.1, bounds.2, rfl⟩

structure Attempt where
  prior : Nat
  claim : Nat
  query : Query
  ramHit : Bool
  essential : Bool -- rewrite or guess that must be resolved even for traversal

abbrev owns (stride : Nat) (a : Attempt) : Prop :=
  1 ≤ a.claim ∧ a.claim = active stride (advance a.prior a.query.logic a.ramHit)

variable {α : Type}

-- This is a worker's walk. Only the second component enters a record.
-- RAM hits return immediately even in an owned group. Otherwise resolve
-- means a genuine solver call. For an unowned nonessential question,
-- predict may also return the ordinary solver result (e.g. first BV miss).
-- That traversal choice can affect the next query but never sends a record.
def walk (stride : Nat) (resolve predict : Attempt → α) (a : Attempt) :
    α × Option (Query × α) :=
  if a.ramHit then (resolve a, none)
  else if owns stride a
  then (resolve a, some (a.query, resolve a))
  else (if a.essential then resolve a else predict a, none)

theorem ram_hit (stride : Nat) (resolve predict : Attempt → α) (a : Attempt)
    (hit : a.ramHit = true) : walk stride resolve predict a = (resolve a, none) := by
  simp [walk, hit]

-- A cached integer GAVE_UP triggers a BV query without consuming an
-- ordinal. The unowned worker may predict its nonessential follow-up
-- during traversal. Neither answer enters the outgoing record.
theorem bv_after_hit (stride : Nat) (resolve predict : Attempt → α) (gaveUp : α)
    (i b : Attempt) (integer : i.query.logic = .integer) (hit : i.ramHit = true)
    (inconclusive : resolve i = gaveUp) (follow : b.prior = advance i.prior i.query.logic i.ramHit)
    (bv : b.query.logic = .bitVector) (miss : b.ramHit = false) (routine : b.essential = false)
    (unowned : ¬ owns stride b) :
    walk stride resolve predict i = (gaveUp, none) ∧
    advance b.prior b.query.logic b.ramHit = i.prior ∧
    walk stride resolve predict b = (predict b, none) := by
  rw [ram_hit stride resolve predict i hit, inconclusive]
  simp [advance, follow, integer, hit, bv, walk, miss, unowned, routine]

-- Before any integer miss, both the pipe's unclaimed marker and the
-- active group can be zero. Their equality never licenses publication.
theorem zero_group_unowned (stride : Nat) (resolve predict : Attempt → α) (a : Attempt)
    (initial : a.prior = 0) (bv : a.query.logic = .bitVector) :
    ¬ owns stride a ∧ (walk stride resolve predict a).2 = none := by
  have unowned : ¬ owns stride a := by
    simp [owns, advance, active, initial, bv]
    omega
  refine ⟨unowned, ?_⟩
  cases h : a.ramHit <;> simp [walk, h, unowned]

theorem essential_solved (stride : Nat) (resolve predict : Attempt → α) (a : Attempt)
    (required : a.essential = true) : (walk stride resolve predict a).1 = resolve a := by
  unfold walk
  rw [ite_eq_left required]
  split
  · rfl
  · split <;> rfl

theorem owner_only {stride : Nat} {resolve predict : Attempt → α} {a : Attempt}
    {packet : Query × α} (sent : (walk stride resolve predict a).2 = some packet) :
    a.ramHit = false ∧ owns stride a ∧ packet = (a.query, resolve a) := by
  unfold walk at sent
  split at sent
  · contradiction
  rename_i miss
  split at sent
  · rename_i owner
    exact ⟨by simpa using miss, owner, (Option.some.inj sent).symm⟩
  · contradiction

def replay (main : Query → α) (q : Query) : Option (Query × α) → α
  | none => main q
  | some (key, answer) => if key = q then answer else main q

-- The parent can encounter any record of any worker walk, or none on a
-- missed claim, worker failure or rejected fallback. A record selected by
-- a divergent ordinal still has to match the current question exactly.
theorem replay_sound (stride : Nat) (valid : Query → α → Prop)
    (main : Query → α) (resolve predict : Attempt → α)
    (mainOK : ∀ q, valid q (main q)) (actualOK : ∀ a, valid a.query (resolve a))
    (trace : List Attempt) (q : Query) (packet : Option (Query × α))
    (source : ∀ p, packet = some p →
      p ∈ trace.filterMap (fun a => (walk stride resolve predict a).2)) :
    valid q (replay main q packet) := by
  cases packet with
  | none => exact mainOK q
  | some p =>
    obtain ⟨a, _, sent⟩ := List.mem_filterMap.mp (source p rfl)
    rw [(owner_only sent).2.2, replay]
    split
    · rename_i same
      exact same ▸ actualOK a
    · exact mainOK q

-- The same ordinal and command can observe different prefix bytes.
-- Replaying by group alone would turn a negative answer into a positive.
theorem ordinal_unsound :
    let q : Query := ⟨[0], [4], [7], .integer, 300000⟩
    let a : Attempt := ⟨0, 1, {q with context := [1]}, false, false⟩
    let solve := fun key : Query => key.context == [1]
    let sent := (walk 8 (fun s => solve s.query) (fun _ => true) a).2
    owns 8 a ∧ a.claim = group 8 0 ∧ sent = some (a.query, true) ∧
      solve q = false ∧ replay solve q sent = false := by decide

-- Even a perfect query match would not make a fabricated reply safe.
theorem prediction_unsound :
    let q : Query := ⟨[], [4], [7], .integer, 300000⟩
    let a : Attempt := ⟨0, 2, q, false, false⟩
    let step := walk 8 (fun _ => false) (fun _ => true) a
    step = (true, none) ∧ replay (fun _ => false) q step.2 = false ∧
      replay (fun _ => false) q (some (q, step.1)) = true := by decide

-- Identical prefix, scope, logic and command do not ensure identical
-- results at a smaller budget. Model a solver that can exhaust its fuel.
theorem budget_unsound :
    let q : Query := ⟨[1], [4], [7], .integer, 20000⟩
    let other := {q with budget := 300000}
    let solve := fun key : Query => decide (key.budget ≥ 100000)
    solve other = true ∧ solve q = false ∧
      replay solve q (some (other, solve other)) = false := by decide

run_cmd do
  for name in [``bounded, ``monotone, ``contiguous, ``tail_group, ``stride_one_tail, ``dispatch, ``freeze,
               ``ram_hit, ``bv_after_hit, ``zero_group_unowned,
               ``tick_sound, ``essential_solved, ``owner_only, ``replay_sound, ``ordinal_unsound,
               ``prediction_unsound, ``budget_unsound] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveBatch
