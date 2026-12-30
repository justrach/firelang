import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveOptionalRole

-- Wire codes are the solver result plus one. An unmarked bD call
-- has no prediction. Only the two optional sites set a new role.
inductive Role where
  | unmarked | capacity | equality
  deriving DecidableEq

def withRole {α : Type} (outer site : Role) (body : Role → α) : α × Role :=
  (body site, outer)

theorem restores {α : Type} (outer site : Role) (body : Role → α) :
    (withRole outer site body).1 = body site ∧
    (withRole outer site body).2 = outer := ⟨rfl, rfl⟩

structure Query where
  context : List UInt8
  scope : List UInt8
  mode : Nat := 20000
  deriving DecidableEq

structure Offer where
  key : Query
  frozen : Role
  current : Role
  privateOwner : Bool := true
  firstAbsent : Bool := true
  alias : Bool := false
  recovering : Bool := false
  tagged : Bool := false
  eligible : Bool := true
  single : Bool := false
  firstMiss : Nat := 2
  populated : Bool := true
  hasHits : Bool := true
  mayPredictRole : Bool := true
  mayPredictHint : Bool := false

-- A row models the immutable publication and the one answer ultimately
-- associated to its slot. Missing or late replies can fail the join.
structure Reply where
  value : Nat
  extra : Nat := 0
  deriving DecidableEq

structure Row where
  key : Query
  writer : Role
  tagged : Bool := false
  waitOnly : Bool := true
  ready : Bool := false
  reply : Option Reply := none

structure Ticket where
  offer : Offer
  row : Row

-- Eligibility includes the original bounds, queue, slice and key guards.
-- Mode bit 4 also lets a populated, non-single producer defer before
-- the first cache hit, but only under first_miss policy 2.
abbrev deferEnabled (o : Offer) :=
  o.firstMiss = 0 ∨ (o.populated = true ∧ o.hasHits = true) ∨
  (o.mayPredictHint = true ∧ o.populated = true ∧ o.firstMiss = 2 ∧ o.single = false)

abbrev allowed (o : Offer) :=
  deferEnabled o ∧
  o.privateOwner = true ∧ o.firstAbsent = true ∧ o.alias = false ∧
  o.recovering = false ∧ o.eligible = true ∧ o.key.mode = 20000

-- A remainder hint and a dynamic role are distinct mechanisms.
-- Only a non-single, populated, enabled attempt may speculate on a
-- tagged wait-only hint. Ordinary tagged declines need no new role.
abbrev selection (o : Offer) (r : Row) :=
  if o.tagged then
    o.frozen = .unmarked ∧ r.writer = .unmarked ∧
    (r.waitOnly = false ∨ (o.mayPredictHint = true ∧ o.populated = true ∧ o.single = false))
  else
    o.mayPredictRole = true ∧ o.populated = true ∧
    o.frozen ≠ .unmarked ∧ o.frozen = r.writer ∧ r.waitOnly = true ∧ o.single = false

abbrev matched (o : Offer) (r : Row) :=
  allowed o ∧ o.current = o.frozen ∧ r.key = o.key ∧
  r.tagged = o.tagged ∧ r.ready = false ∧ selection o r

def expected (o : Offer) (r : Row) : Nat :=
  if o.tagged then (if r.waitOnly then 2 else 1)
  else if o.frozen = .capacity then 2 else 1

-- These private control sentinels never enter a receipt.
def sentinel (o : Offer) (r : Row) : Nat := if expected o r = 2 then 4 else 5
def continueYes (o : Offer) (r : Row) : Bool := decide (sentinel o r = 4)

theorem prediction (o : Offer) (r : Row) :
    (expected o r = 1 ∨ expected o r = 2) ∧
    continueYes o r = decide (expected o r = 2) := by
  unfold continueYes sentinel expected
  split <;> split <;> decide

abbrev Receipt := Query × Nat

-- Settlement only uses the frozen label. The surrounding caller may
-- have restored a completely different role by the time the reply arrives.
def confirm (t : Ticket) : Option Receipt := do
  let a ← t.row.reply
  if a.value = expected t.offer t.row ∧ a.extra = 0 then
    some (t.offer.key, a.value)
  else none

-- The ordinary route needs the complete current query and a real reply.
def actual (q : Query) (r : Row) : Option Receipt := do
  let a ← r.reply
  if r.key = q ∧ (a.value = 1 ∨ a.value = 2) ∧ a.extra = 0 then
    some (q, a.value)
  else none

theorem confirmed_exact (o : Offer) (r : Row) (v : Receipt) (matchOK : matched o r)
    (ok : confirm ⟨o,r⟩ = some v) :
    actual o.key r = some v ∧ continueYes o r = decide (v.2 = 2) := by
  obtain ⟨code, branch⟩ := prediction o r
  have eq := matchOK.2.2.1
  cases reply : r.reply with
  | none => simp [confirm, reply] at ok
  | some a =>
    by_cases h : a.value = expected o r ∧ a.extra = 0
    · simp [confirm, reply, h] at ok
      rw [← ok]
      simp [actual, reply, eq, h, code, branch]
    · simp [confirm, reply, h] at ok

-- Each branch can choose an entirely different sequence of later
-- obligations or a different output. Other synchronous work is implicit.
inductive Plan where
  | done (out : Nat)
  | test (o : Offer) (yes no : Plan)

abbrev Draft := Nat × List Ticket
abbrev Result := Nat × List Receipt

def walk : Plan → List Row → Option Draft
  | .done out, _ => some (out, [])
  | .test _ _ _, [] => none
  | .test o yes no, r :: rs =>
    if matched o r then do
      let future := if continueYes o r then walk yes rs else walk no rs
      let next ← future
      some (next.1, ⟨o,r⟩ :: next.2)
    else none

def ordinary : Plan → List Row → Option Result
  | .done out, _ => some (out, [])
  | .test _ _ _, [] => none
  | .test o yes no, r :: rs => do
    let v ← actual o.key r
    let next ← if v.2 = 2 then ordinary yes rs else ordinary no rs
    some (next.1, v :: next.2)

def settle : List Ticket → Option (List Receipt)
  | [] => some []
  | t :: ts => do
    let v ← confirm t
    let vs ← settle ts
    some (v :: vs)

def commit (p : Plan) (rows : List Row) : Option Result := do
  let draft ← walk p rows
  let receipts ← settle draft.2
  some (draft.1, receipts)

-- Every committed path has the same output and the same exact answers,
-- in request order, as a traversal driven solely by the actual replies.
theorem serial_path (p : Plan) (rows : List Row) (d : Draft) (vs : List Receipt)
    (h : walk p rows = some d) (j : settle d.2 = some vs) :
    ordinary p rows = some (d.1, vs) := by
  induction p generalizing rows d vs with
  | done out => simp [walk] at h; subst d; simp [settle] at j; simp [ordinary,j]
  | test o yes no iy ino =>
    cases rows with
    | nil => simp [walk] at h
    | cons r rs =>
      by_cases m : matched o r
      · rw [walk, ite_eq_left m] at h
        cases next : (if continueYes o r then walk yes rs else walk no rs) with
        | none => simp [next] at h
        | some draft =>
          simp only [next] at h
          change some (draft.1, Ticket.mk o r :: draft.2) = some d at h
          obtain rfl := Option.some.inj h
          cases one : confirm ⟨o,r⟩ with
          | none => simp [settle, one] at j
          | some v =>
            cases rest : settle draft.2 with
            | none => simp [settle, one, rest] at j
            | some tail =>
              simp [settle, one, rest] at j
              subst vs
              obtain ⟨real, branch⟩ := confirmed_exact o r v m one
              by_cases pos : v.2 = 2
              · simp [branch, pos] at next
                simp [ordinary, real, pos, iy _ _ _ next rest]
              · simp [branch, pos] at next
                simp [ordinary, real, pos, ino _ _ _ next rest]
      · simp [walk, m] at h

theorem refinement (p : Plan) (rows : List Row) (v : Result) (h : commit p rows = some v) :
    ordinary p rows = some v := by
  cases first : walk p rows with
  | none => simp [commit, first] at h
  | some d =>
    cases last : settle d.2 with
    | none => simp [commit, first, last] at h
    | some vs =>
      simp [commit, first, last] at h
      rw [← h]
      exact serial_path p rows d vs first last


-- The response relation may be nondeterministic. It is an assumption
-- on replies from the original solver paths, never on a role prediction.
abbrev Genuine := Query → Nat → Prop
abbrev sourced (bound : Genuine) (rows : List Row) :=
  ∀ r ∈ rows, ∀ a, r.reply = some a → bound r.key a.value

theorem actual_genuine (bound : Genuine) (r : Row) (q : Query) (v : Receipt)
    (source : ∀ a, r.reply = some a → bound r.key a.value) (h : actual q r = some v) :
    bound v.1 v.2 := by
  cases reply : r.reply with
  | none => simp [actual, reply] at h
  | some a =>
    by_cases ok : r.key = q ∧ (a.value = 1 ∨ a.value = 2) ∧ a.extra = 0
    · have eq := ok.1
      have val : (q, a.value) = v := by
        simp [actual, reply, eq, ok.2.1, ok.2.2] at h
        exact h
      rw [← val, ← eq]
      exact source a reply
    · simp [actual, reply, ok] at h

theorem ordinary_genuine (bound : Genuine) (p : Plan) (rows : List Row) (v : Result)
    (source : sourced bound rows) (h : ordinary p rows = some v) :
    ∀ a ∈ v.2, bound a.1 a.2 := by
  induction p generalizing rows v with
  | done out =>
    simp [ordinary] at h
    simp [← h]
  | test o yes no iy ino =>
    cases rows with
    | nil => simp [ordinary] at h
    | cons r rs =>
      have src : sourced bound rs :=
        fun row mem => source row (List.mem_cons_of_mem _ mem)
      cases got : actual o.key r with
      | none => simp [ordinary, got] at h
      | some a =>
        have first := actual_genuine bound r o.key a (source r (by simp)) got
        by_cases pos : a.2 = 2
        · cases later : ordinary yes rs with
          | none => simp [ordinary, got, pos, later] at h
          | some x =>
            simp [ordinary, got, pos, later] at h
            subst v
            exact List.forall_mem_cons.mpr ⟨first, iy rs x src later⟩
        · cases later : ordinary no rs with
          | none => simp [ordinary, got, pos, later] at h
          | some x =>
            simp [ordinary, got, pos, later] at h
            subst v
            exact List.forall_mem_cons.mpr ⟨first, ino rs x src later⟩

theorem genuine_receipts (bound : Genuine) (p : Plan) (rows : List Row) (v : Result)
    (source : sourced bound rows) (h : commit p rows = some v) :
    ∀ a ∈ v.2, bound a.1 a.2 :=
  ordinary_genuine bound p rows v source (refinement p rows v h)

theorem any_failed_join (ts : List Ticket) (bad : Ticket) (rest : List Ticket)
    (h : confirm bad = none) : settle (ts ++ bad :: rest) = none := by
  induction ts with
  | nil => simp [settle, h]
  | cons t ts ih =>
    cases v : confirm t <;> simp [settle, v, ih]

def deliver (p : Plan) (rows : List Row) (retry : Option Result) : Option Result :=
  match commit p rows with
  | none => retry
  | some v => some v

theorem discarded (p : Plan) (rows : List Row) (retry : Option Result) (d : Draft)
    (built : walk p rows = some d) (failure : settle d.2 = none) :
    deliver p rows retry = retry := by simp [deliver, commit, built, failure]

-- Wakeups provide no evidence. The comparison is for the same sequence
-- of received rows, without any assertion that scheduling preserves time.
def wake (n : Nat) (events : List (Option Row)) : List (Option Row) :=
  List.replicate n none ++ events

theorem wake_inert (n : Nat) (p : Plan) (events : List (Option Row)) :
    commit p ((wake n events).filterMap id) = commit p (events.filterMap id) := by
  induction n with
  | zero => simp [wake]
  | succ n ih =>
    unfold wake at *
    rw [List.replicate_succ]
    exact ih


-- Entered only after the dispatch guards. A conclusive local solve
-- stays on the writer. Otherwise local=3 sends exactly one worker job.
-- Only the speculative writer can see the guess as its continuation.
structure Dispatch where
  localCode : Nat
  writerNext : Nat
  reported : Option Reply

def route (predictionCode : Nat) (direct worker : Option Reply) : Dispatch :=
  match direct with
  | some real => ⟨1, real.value, some real⟩
  | none => ⟨3, predictionCode, worker⟩

theorem route_private (a b : Nat) (direct worker : Option Reply) :
    (route a direct worker).reported = (route b direct worker).reported := by
  cases direct <;> rfl

theorem route_source (guess : Nat) (direct worker : Option Reply) (v : Reply)
    (ok : (route guess direct worker).reported = some v) :
    direct = some v ∨ (direct = none ∧ worker = some v) := by
  cases direct <;> simp_all [route]

-- Counterexamples. Each accepted control is paired with a case that
-- would permit a misleading continuation if a guard were lost.
def sizeQ : Query := ⟨[11,12], [13,14], 20000⟩
def equalQ : Query := ⟨[11,12,13], [14], 20000⟩
def cap : Offer := {key := sizeQ, frozen := .capacity, current := .capacity}
def eqn : Offer := {key := equalQ, frozen := .equality, current := .equality}
def posRow : Row := {key := sizeQ, writer := .capacity, reply := some ⟨2,0⟩}
def negRow : Row := {key := equalQ, writer := .equality, reply := some ⟨1,0⟩}
def remOffer : Offer :=
  {key := sizeQ, frozen := .unmarked, current := .unmarked, tagged := true,
   mayPredictHint := true, hasHits := false}
def remHint : Row := {posRow with writer := .unmarked, tagged := true}
def remPlain : Row := {remHint with waitOnly := false, reply := some ⟨1,0⟩}
def once (o : Offer) : Plan := .test o (.done 11) (.done 12)
def dependent : Plan := .test cap (once eqn) (.done 13)

theorem eligibility_counterexample :
    matched cap posRow ∧ matched eqn negRow ∧
    ¬matched {cap with privateOwner := false} posRow ∧
    ¬matched {cap with firstAbsent := false} posRow ∧
    ¬matched {cap with alias := true} posRow ∧
    ¬matched {cap with recovering := true} posRow ∧
    ¬matched {cap with eligible := false} posRow ∧
    ¬matched {cap with single := true} posRow ∧
    ¬matched {cap with populated := false, firstMiss := 0} posRow ∧
    ¬matched {cap with mayPredictRole := false} posRow := by
  repeat' first | apply And.intro | decide

theorem scope_counterexample :
    sizeQ.context ++ sizeQ.scope = equalQ.context ++ equalQ.scope ∧
    ¬matched cap {posRow with key := equalQ} ∧
    ¬matched cap {posRow with key := {sizeQ with scope := [13,15]}} ∧
    ¬matched cap {posRow with key := {sizeQ with context := [11,15]}} ∧
    ¬matched cap {posRow with key := {sizeQ with mode := 154}} ∧
    ¬matched {cap with key := {sizeQ with mode := 300000}}
      {posRow with key := {sizeQ with mode := 300000}} := by
  repeat' first | apply And.intro | decide

theorem role_counterexample :
    withRole .equality .capacity id = (.capacity, .equality) ∧
    ¬matched {cap with current := .equality} posRow ∧
    ¬matched cap {posRow with writer := .equality} ∧
    ¬matched cap {posRow with tagged := true} ∧
    ¬matched cap {posRow with waitOnly := false} ∧
    ¬matched cap {posRow with ready := true} ∧
    ¬matched {cap with frozen := .unmarked, current := .unmarked}
      {posRow with writer := .unmarked} := by
  repeat' first | apply And.intro | decide

theorem hint_counterexample :
    matched remOffer remHint ∧ matched remOffer remPlain ∧
    matched {remOffer with hasHits := true} remHint ∧
    ¬matched {remOffer with firstMiss := 1} remHint ∧
    ¬matched {remOffer with populated := false} remHint ∧
    ¬matched {remOffer with mayPredictHint := false, hasHits := true} remHint ∧
    ¬matched {remOffer with single := true, hasHits := true} remHint ∧
    ¬matched remOffer {remHint with writer := .capacity} ∧
    matched {remOffer with mayPredictHint := false, hasHits := true} remPlain := by
  repeat' first | apply And.intro | decide

theorem reply_counterexample :
    commit (once cap) [posRow] = some (11, [(sizeQ,2)]) ∧
    commit (once eqn) [negRow] = some (12, [(equalQ,1)]) ∧
    commit (once cap) [{posRow with reply := some ⟨1,0⟩}] = none ∧
    commit (once eqn) [{negRow with reply := some ⟨2,0⟩}] = none ∧
    commit (once cap) [{posRow with reply := some ⟨2,1⟩}] = none ∧
    commit (once eqn) [{negRow with reply := none}] = none ∧
    commit (once cap) [{posRow with reply := some ⟨4,0⟩}] = none ∧
    commit (once eqn) [{negRow with reply := some ⟨5,0⟩}] = none := by decide

theorem tagged_counterexample :
    commit (once remOffer) [remHint] = some (11, [(sizeQ,2)]) ∧
    commit (once remOffer) [remPlain] = some (12, [(sizeQ,1)]) ∧
    commit (once remOffer) [{remHint with reply := some ⟨1,0⟩}] = none ∧
    commit (once remOffer) [{remPlain with reply := some ⟨2,0⟩}] = none := by decide

theorem late_counterexample :
    let wrong := [posRow, {negRow with reply := some ⟨2,0⟩}]
    commit dependent [posRow, negRow] = some (12, [(sizeQ,2), (equalQ,1)]) ∧
    ((walk dependent wrong).map Prod.fst) = some 12 ∧
    ordinary dependent wrong = some (11, [(sizeQ,2), (equalQ,2)]) ∧
    commit dependent wrong = none ∧
    deliver dependent wrong (ordinary dependent wrong) =
      some (11, [(sizeQ,2), (equalQ,2)]) ∧
    deliver dependent wrong none = none := by decide

theorem worker_counterexample :
    (route 2 none (some ⟨1,0⟩)).writerNext = 2 ∧
    (route 2 none (some ⟨1,0⟩)).localCode = 3 ∧
    (route 2 none (some ⟨1,0⟩)).reported = some ⟨1,0⟩ ∧
    (route 2 none none).reported = none ∧
    (route 1 (some ⟨2,0⟩) none).localCode = 1 ∧
    (route 1 (some ⟨2,0⟩) none).writerNext = 2 ∧
    (route 1 (some ⟨2,0⟩) none).reported = some ⟨2,0⟩ := by decide

run_cmd do
  let thms := [
    ``restores, ``prediction, ``confirmed_exact, ``serial_path,
    ``refinement, ``actual_genuine, ``ordinary_genuine, ``genuine_receipts,
    ``any_failed_join, ``discarded, ``wake_inert, ``route_private, ``route_source,
    ``eligibility_counterexample, ``scope_counterexample, ``role_counterexample,
    ``hint_counterexample, ``reply_counterexample, ``tagged_counterexample,
    ``late_counterexample, ``worker_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveOptionalRole: audited {thms.length} theorems"
end Fire.LiveOptionalRole
