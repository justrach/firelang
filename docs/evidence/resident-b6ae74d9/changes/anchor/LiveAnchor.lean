import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveAnchor

abbrev Bytes := List UInt8

-- Complete canonical backend input, evaluated after the checked walk.
-- Protected, inherited pages are part of the image. No hash comparison.
structure Image where
  head : Nat
  arena : List Nat
  source : Bytes
  deriving DecidableEq

structure Input where
  image : Image
  request : Bytes
  reply : Bytes
  deriving DecidableEq

inductive Answer where
  | proved | refuted
  deriving DecidableEq

structure Parent where
  checked : Input
  queueConfirmed : Bool
  inherited : Option Answer
  walked : Bool
  proofPermission : Bool
  publication : Bool

structure Worker where
  guess : Input
  guessedPermission : Bool
  ready : Bool
  joinFirst : Bool
  joined : Bool
  -- Results of the cleanup operations if the fallback path runs.
  reaped : Bool
  discarded : Bool

-- The writer can run before queue launch. Its writes are private until
-- the comparison barrier. A check step cannot depend on a speculative result.
inductive Step where
  | check (f : Parent → Parent)
  | speculate (g : Worker → Worker)

abbrev State := Parent × Worker

def step (s : State) : Step → State
  | .check f => (f s.1, s.2)
  | .speculate g => (s.1, g s.2)

def checkOnly (p : Parent) : Step → Parent
  | .check f => f p
  | .speculate _ => p

def guessOnly (w : Worker) : Step → Worker
  | .check _ => w
  | .speculate g => g w

theorem isolation (steps : List Step) (s : State) :
    steps.foldl step s = (steps.foldl checkOnly s.1, steps.foldl guessOnly s.2) := by
  induction steps generalizing s with
  | nil => rfl
  | cons x xs ih =>
    cases x <;> simp only [List.foldl_cons, ih, step, checkOnly, guessOnly]

-- In join-first mode a missing successful join can still trigger cleanup
-- before FETCH. Once a transaction is under way, failure stops the attempt.
def compareReady (p : Parent) (w : Worker) : Bool :=
  p.queueConfirmed && p.inherited.isSome && p.walked && w.ready &&
  p.checked.image == w.guess.image && p.checked.request == w.guess.request &&
  (!w.joinFirst || w.joined)

inductive Route where
  | stop | lower | usePreview
  deriving DecidableEq

def select (p : Parent) (w : Worker) : Route :=
  if compareReady p w then
    if w.joined && p.checked.reply == w.guess.reply then .usePreview else .stop
  else if w.reaped && w.discarded then .lower else .stop

theorem clean_before_lower (p : Parent) (w : Worker) :
    select p w = .lower ↔ compareReady p w = false ∧ w.reaped ∧ w.discarded := by
  unfold select
  split <;> split <;> simp_all

theorem no_replay (p : Parent) (w : Worker) (h : compareReady p w)
    (bad : w.joined = false ∨ p.checked.reply ≠ w.guess.reply) :
    select p w = .stop := by
  rcases bad with h' | h' <;> simp [select, h, h']

theorem selection (p : Parent) (w : Worker) :
    select p w = .usePreview ↔
    compareReady p w ∧ w.joined ∧ p.checked.reply = w.guess.reply := by
  unfold select
  split <;> split <;> simp_all

theorem exact_preview (p : Parent) (w : Worker) (h : select p w = .usePreview) :
    p.queueConfirmed ∧ p.inherited.isSome ∧ p.walked ∧ w.ready ∧ w.joined ∧
      p.checked = w.guess := by
  obtain ⟨hc,hj,hr⟩ := (selection p w).mp h
  simp [compareReady, and_assoc] at hc
  obtain ⟨hq,hi,hw,hs,he,hreq,_⟩ := hc
  refine ⟨hq,hi,hw,hs,hj,?_⟩
  cases a : p.checked
  cases b : w.guess
  simp_all

-- Selection is provisional. The parent's proof close and publication
-- permission remain mandatory even when the native object is already ready.
def released (p : Parent) (w : Worker) : Route :=
  if p.walked && p.proofPermission && p.publication then select p w else .stop

theorem authorization (p : Parent) (w : Worker) (h : released p w = .usePreview) :
    p.queueConfirmed ∧ p.inherited.isSome ∧ p.walked ∧ w.ready ∧ w.joined ∧
    p.checked = w.guess ∧ p.proofPermission ∧ p.publication := by
  unfold released at h
  split at h
  · rename_i hg
    obtain ⟨hq,hi,hw,hs,hj,he⟩ := exact_preview p w h
    simp at hg
    exact ⟨hq,hi,hw,hs,hj,he,hg.1.2,hg.2⟩
  · cases h

theorem local_publication (p : Parent) (w : Worker) (h : released p w = .lower) :
    w.reaped ∧ w.discarded ∧ p.walked ∧ p.proofPermission ∧ p.publication := by
  unfold released at h
  split at h
  · rename_i hg
    obtain ⟨_,reap,clear⟩ := (clean_before_lower p w).mp h
    simp at hg
    exact ⟨reap,clear,hg.1.1,hg.1.2,hg.2⟩
  · cases h

theorem guessed_permission_irrelevant (p : Parent) (w : Worker) (b : Bool) :
    released p {w with guessedPermission := b} = released p w := rfl

abbrev Emit := Input → Bytes

def observe (emit : Emit) (s : State) : Option Bytes :=
  match released s.1 s.2 with
  | .usePreview => some (emit s.2.guess)
  | .lower => some (emit s.1.checked)
  | .stop => none

-- No rejected or failed attempt promises progress. Every observed object
-- agrees with ordinary emission from the checked parent.
theorem refinement (emit : Emit) (p : Parent) (w : Worker) (obj : Bytes)
    (h : observe emit (p,w) = some obj) :
    p.walked ∧ p.proofPermission ∧ p.publication ∧ obj = emit p.checked := by
  cases hr : released p w with
  | stop => simp [observe, hr] at h
  | lower =>
    simp [observe, hr] at h
    unfold released at hr
    split at hr
    · rename_i hg
      simp at hg
      exact ⟨hg.1.1,hg.1.2,hg.2,h.symm⟩
    · cases hr
  | usePreview =>
    obtain ⟨_,_,walk,_,_,eq,permission,publish⟩ := authorization p w hr
    simp [observe, hr] at h
    exact ⟨walk,permission,publish, by rw [eq, h]⟩

-- The schedule can change the prediction, its readiness and the selected
-- route. Conditional on both executions publishing, their bytes agree.
theorem same_output (emit : Emit) (p : Parent) (early ordinary : Worker) (a b : Bytes)
    (ha : observe emit (p,early) = some a) (hb : observe emit (p,ordinary) = some b) :
    a = b :=
  (refinement emit p early a ha).2.2.2.trans (refinement emit p ordinary b hb).2.2.2.symm

theorem overlap (emit : Emit) (s : State) (before checks after : List Step)
    (guess : Worker → Worker) (only : ∀ e ∈ checks, ∃ f, e = .check f) :
    observe emit ((before ++ [Step.speculate guess] ++ checks ++ after).foldl step s) =
    observe emit ((before ++ checks ++ [Step.speculate guess] ++ after).foldl step s) := by
  have commute : ∀ t : State, checks.foldl step (step t (.speculate guess)) =
      step (checks.foldl step t) (.speculate guess) := by
    induction checks with
    | nil => intro t; rfl
    | cons e rest ih =>
      obtain ⟨f,rfl⟩ := only e (by simp)
      intro t
      exact ih (fun x hx => only x (by simp [hx])) (step t (.check f))
  simp only [List.foldl_append, List.foldl_cons, List.foldl_nil, commute]

-- Concrete witnesses use a small complete image and a nonempty reply.
def input : Input := ⟨⟨1024,[5,8,13],[99]⟩,[4],[7]⟩
def checked : Parent := ⟨input,true,some .proved,true,true,true⟩
def worker : Worker := ⟨input,true,true,false,true,true,true⟩
def exampleEmit (i : Input) := i.image.source ++ i.request ++ i.reply

theorem reachable :
    released checked worker = .usePreview ∧
    observe exampleEmit (checked,worker) = some [99,4,7] := by decide

theorem changed_route :
    let early := {worker with guess := {input with image := {input.image with source := [98]}}}
    released checked early = .lower ∧ released checked worker = .usePreview ∧
    observe exampleEmit (checked,early) = observe exampleEmit (checked,worker) := by decide

theorem queue_counterexample :
    released {checked with queueConfirmed := false} worker = .lower ∧
    released {checked with inherited := none} worker = .lower ∧
    released {checked with walked := false} worker = .stop := by decide

theorem join_counterexample :
    released checked {worker with joined := false} = .stop ∧
    released checked {worker with joinFirst := true, joined := false} = .lower := by decide

theorem image_counterexample :
    released checked {worker with guess := {input with image := {input.image with arena := [5,8,14]}}} = .lower ∧
    released checked {worker with guess := {input with image := {input.image with source := [98]}}} = .lower ∧
    released checked {worker with guess := {input with image := {input.image with head := 1025}}} = .lower := by decide

theorem wire_counterexample :
    released checked {worker with guess := {input with request := [5]}} = .lower ∧
    released checked {worker with guess := {input with reply := [6]}} = .stop := by decide

theorem permission_counterexample :
    worker.guessedPermission = true ∧ select checked worker = .usePreview ∧
    observe exampleEmit ({checked with proofPermission := false},worker) = none ∧
    observe exampleEmit ({checked with publication := false},worker) = none ∧
    released checked {worker with guessedPermission := false} = .usePreview := by decide

theorem discard_counterexample :
    released checked {worker with ready := false, reaped := false} = .stop ∧
    released checked {worker with ready := false, discarded := false} = .stop ∧
    released checked {worker with ready := false} = .lower ∧
    released {checked with proofPermission := false} {worker with ready := false} = .stop := by decide

run_cmd do
  let thms := [``isolation, ``clean_before_lower, ``no_replay, ``selection,
    ``exact_preview, ``authorization, ``local_publication, ``guessed_permission_irrelevant,
    ``refinement, ``same_output, ``overlap, ``reachable, ``changed_route, ``queue_counterexample,
    ``join_counterexample, ``image_counterexample, ``wire_counterexample,
    ``permission_counterexample, ``discard_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveAnchor: audited {thms.length} theorems"
end Fire.LiveAnchor
