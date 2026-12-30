import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveRenew

-- One prepared checker. The serial is a ghost identity for a generation's
-- resources, independent of reuse of process IDs and descriptor numbers.
inductive Poll where
  | readable | timeout | failed
  deriving DecidableEq

structure Initial where
  serial : Nat
  preparedOwner : Bool
  started : Bool
  poll : Poll
  closed : Bool
  confirmed : Bool

inductive Ticket where
  | stop
  | ordinary
  | once (old : Nat)
  deriving DecidableEq

-- Only a true timeout can leave a ticket. The original manager may have
-- already won the expiry race. Even then the owner must join it.
def finish (i : Initial) : Ticket :=
  if i.preparedOwner ∧ i.started ∧ i.poll ≠ .readable then
    if i.closed ∧ i.confirmed then
      if i.poll = .timeout then .once i.serial else .ordinary
    else .stop
  else .ordinary

theorem retired_iff (i : Initial) (s : Nat) :
    finish i = .once s ↔ i.preparedOwner ∧ i.started ∧ i.poll = .timeout ∧
      i.closed ∧ i.confirmed ∧ i.serial = s := by
  cases hp : i.poll <;> simp [finish, hp]
  all_goals split <;> try simp_all
  all_goals split <;> try simp_all

theorem fail_closed (i : Initial) (a : i.preparedOwner) (b : i.started)
    (c : i.poll ≠ .readable) (h : i.closed = false ∨ i.confirmed = false) :
    finish i = .stop := by
  rcases h with d | d <;> simp [finish, a, b, c, d]

-- none includes EOF and a failed exact single-byte read. Setup records
-- successful allocation and initialization at the point just before fork.
structure Request where
  byte : Option UInt8
  sourceOK : Bool
  sameOwner : Bool
  inactive : Bool
  noManager : Bool
  eligible : Bool
  gateInit : Bool
  freshRows : Bool
  freshPipes : Bool
  forkOK : Bool

def ready (r : Request) : Bool :=
  r.byte == some 83 && r.sourceOK && r.sameOwner && r.inactive && r.noManager && r.eligible &&
  r.gateInit && r.freshRows && r.freshPipes && r.forkOK

inductive Resource where
  | gate | rows | wake | life | jobs | replies

structure Pool where
  origin : Resource → Nat
  waiting : Nat
  joined : Nat
  solved : Nat
  released : Bool
  issued : List Nat

def init (s : Nat) : Pool := ⟨fun _ => s, 0, 0, 0, false, []⟩

-- The negative-fd branch returns immediately. There is no new poll and
-- no retry ticket on failure. The ordinary path emits no *renewed* pool.
def attempt (t : Ticket) (r : Request) : Ticket × Option Pool :=
  match t with
  | .once s => (.ordinary, if ready r then some (init (s+1)) else none)
  | .stop => (.stop, none)
  | .ordinary => (.ordinary, none)

theorem renewal (i : Initial) (r : Request) (p : Pool)
    (h : (attempt (finish i) r).2 = some p) :
    (i.preparedOwner ∧ i.started ∧ i.poll = .timeout ∧ i.closed ∧ i.confirmed) ∧
    (r.byte = some 83 ∧ r.sourceOK ∧ r.sameOwner ∧ r.inactive ∧ r.noManager ∧ r.eligible ∧ r.gateInit ∧
     r.freshRows ∧ r.freshPipes ∧ r.forkOK) ∧ p = init (i.serial+1) := by
  cases ht : finish i with
  | stop | ordinary => simp [ht, attempt] at h
  | once s =>
    obtain ⟨a,b,c,d,e,rfl⟩ := (retired_iff i s).mp ht
    simp [ht, attempt] at h
    exact ⟨⟨a,b,c,d,e⟩, by simpa [ready, and_assoc] using h.1, h.2.symm⟩

theorem separation (i : Initial) (r : Request) (p : Pool)
    (h : (attempt (finish i) r).2 = some p) :
    (∀ x y, p.origin x ≠ (init i.serial).origin y) ∧
      p.waiting = 0 ∧ p.joined = 0 ∧ p.solved = 0 ∧
      p.released = false ∧ p.issued = [] := by
  rw [(renewal i r p h).2.2]
  simp [init]

def count : Ticket → List Request → Nat
  | _, [] => 0
  | t, r :: rs =>
    let (next, pool) := attempt t r
    (if pool.isSome then 1 else 0) + count next rs

theorem spent (t : Ticket) (r : Request) (rs : List Request) :
    count (attempt t r).1 rs = 0 := by
  induction rs with
  | nil => rfl
  | cons a as ih => cases t <;> simp [count, attempt] at ih ⊢ <;> exact ih

theorem at_most_once (t : Ticket) (rs : List Request) : count t rs ≤ 1 := by
  cases rs with
  | nil => exact Nat.zero_le 1
  | cons r more => simp only [count, spent, Nat.add_zero]; split <;> decide

-- The inherited first lookup and the ordinary row are separate events.
-- Tags stand for exact values. worker checks include policy and scope.
structure Lookup where
  key : Nat
  answer : Nat
  deriving DecidableEq

structure Use where
  firstHit : Option Lookup
  selectOK : Bool
  wonReadyCAS : Bool
  gateEOF : Bool
  workerOK : Bool
  replay : Lookup
  issuedAndChecked : Bool
  rowAnswer : Nat

def ordinary (u : Use) : Option Nat :=
  if u.firstHit = some u.replay ∧ u.selectOK ∧ u.wonReadyCAS ∧
      u.gateEOF ∧ u.workerOK ∧ u.issuedAndChecked then some u.rowAnswer else none

-- fromPipe is the actual origin of a received row, a ghost fact about
-- channel isolation. There is no generation field in the wire message.
def observe (p : Pool) (fromPipe : Nat) (u : Use) : Option Nat :=
  if p.origin .replies = fromPipe then ordinary u else none

theorem unchanged (i : Initial) (r : Request) (p : Pool)
    (h : (attempt (finish i) r).2 = some p) (u : Use) :
    observe p (i.serial+1) u = ordinary u ∧ observe p i.serial u = none := by
  rw [(renewal i r p h).2.2]
  simp [observe, init]

theorem authorized (p : Pool) (s : Nat) (u : Use) (v : Nat)
    (h : observe p s u = some v) :
    p.origin .replies = s ∧ u.firstHit = some u.replay ∧ u.selectOK ∧
      u.wonReadyCAS ∧ u.gateEOF ∧ u.workerOK ∧ u.issuedAndChecked ∧ u.rowAnswer = v := by
  simpa [observe, ordinary, and_assoc] using h

def idle : Initial := ⟨7, true, true, .timeout, true, true⟩
def good : Request := ⟨some 83, true, true, true, true, true, true, true, true, true⟩
def hit : Use := ⟨some ⟨5,1⟩, true, true, true, true, ⟨5,1⟩, true, 2⟩

theorem reachable :
    (attempt (finish idle) good).2 = some (init 8) ∧
    observe (init 8) 8 hit = some 2 := by constructor <;> rfl

theorem permit_counterexample :
    count (finish idle) [{good with byte := none}] = 0 ∧
    count (finish idle) [{good with byte := some 82}] = 0 ∧
    count (finish idle) [{good with sourceOK := false}] = 0 := by decide

theorem retirement_counterexample :
    finish {idle with confirmed := false} = .stop ∧
    finish {idle with closed := false} = .stop ∧
    count (finish {idle with poll := .readable}) [good] = 0 ∧
    count (finish {idle with poll := .failed}) [good] = 0 ∧
    count (finish idle) [{good with sameOwner := false}] = 0 ∧
    count (finish idle) [{good with inactive := false}] = 0 ∧
    count (finish {idle with started := false}) [good] = 0 ∧
    count (finish idle) [{good with noManager := false}] = 0 := by decide

theorem initialization_counterexample :
    count (finish idle) [{good with eligible := false}] = 0 ∧
    count (finish idle) [{good with gateInit := false}] = 0 ∧
    count (finish idle) [{good with freshRows := false}] = 0 ∧
    count (finish idle) [{good with freshPipes := false}] = 0 := by decide

theorem repeat_counterexample :
    count (finish idle) [good,good] = 1 ∧
    count (finish idle) [{good with forkOK := false},good] = 0 := by decide

theorem warming_counterexample :
    observe (init 8) 7 hit = none ∧
    observe (init 8) 8 {hit with firstHit := none} = none ∧
    observe (init 8) 8 {hit with wonReadyCAS := false} = none ∧
    observe (init 8) 8 {hit with replay := ⟨6,1⟩} = none ∧
    observe (init 8) 8 {hit with issuedAndChecked := false} = none := by decide

run_cmd do
  let thms := [``retired_iff, ``fail_closed, ``renewal, ``separation, ``spent,
    ``at_most_once, ``unchanged, ``authorized, ``reachable, ``permit_counterexample,
    ``retirement_counterexample, ``initialization_counterexample, ``repeat_counterexample,
    ``warming_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveRenew: audited {thms.length} theorems"
end Fire.LiveRenew
