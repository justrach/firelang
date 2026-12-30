import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveMail

-- A positive ticket identifies a single-use cell, not a proof obligation.
structure Entry where
  ticket : Nat
  word : UInt32
  deriving DecidableEq, Repr

abbrev Pool := Nat → Option (Entry × Nat)
def put (m : Pool) (e : Entry) (old : Nat) : Pool :=
  fun i => if i = e.ticket then some (e,old) else m i

inductive Chain (m : Pool) : Nat → List Entry → Prop
  | empty : Chain m 0 []
  | cons {e : Entry} {link : Nat} {tail : List Entry} :
      e.ticket ≠ 0 → m e.ticket = some (e,link) →
      Chain m link tail → Chain m e.ticket (e::tail)

-- Follow actual links. Reversing on the way out is equivalent to reading
-- an array in descending index order. A malformed chain cannot supply a prefix.
def readBatch (m : Pool) : Nat → Nat → List Entry → Option (List Entry)
  | _, 0, acc => some acc
  | 0, _+1, _ => none
  | fuel+1, i+1, acc =>
    match m (i+1) with
    | none => none
    | some (e,next) => readBatch m fuel next (e::acc)

theorem fresh_update {m : Pool} {i : Nat} {xs : List Entry}
    (h : Chain m i xs) (e : Entry) (unused : m e.ticket = none) (old : Nat) :
    Chain (put m e old) i xs := by
  induction h with
  | empty => exact .empty
  | @cons p link tail pos found _ ih =>
    have ne : p.ticket ≠ e.ticket := by
      intro eq
      rw [eq, unused] at found
      cases found
    exact .cons pos (by simp [put, ne, found]) ih

theorem reverse_chain {m : Pool} {i : Nat} {xs : List Entry} (h : Chain m i xs)
    (acc : List Entry) (fuel : Nat) (room : xs.length ≤ fuel) :
    readBatch m fuel i acc = some (xs.reverse ++ acc) := by
  induction h generalizing acc fuel with
  | empty => simp [readBatch]
  | @cons e link tail pos found _ ih =>
    have aux : ∀ j : Nat, e.ticket = j+1 →
        readBatch m fuel e.ticket acc = some ((e::tail).reverse ++ acc) := by
      intro j hj
      cases fuel with
      | zero => simp at room
      | succ n =>
        rw [hj] at found ⊢
        simp [readBatch, found, ih (e::acc) n (by simpa using room)]
    exact aux (e.ticket-1) (by omega)

def owner (xs : List Entry) := xs.reverse.head?.map Entry.ticket

theorem owner_nonempty (x : Entry) (xs : List Entry) :
    owner (x::xs) ≠ none := by
  simp [owner, List.head?_append]

theorem owner_preserved (x y : Entry) (xs : List Entry) :
    owner (x::y::xs) = owner (y::xs) := by
  simp [owner, List.head?_append]

structure State where
  mem : Pool := fun _ => none
  head : Nat := 0
  wake : Option Nat := none
  arrivals : Nat := 0
  cuts : Nat := 0
  localQ : List Entry := []
  -- Ghost fields record successful publication order and reader history.
  stack : List Entry := []
  sent : List Entry := []
  seen : List Entry := []

def bound : Nat := 8192

structure Valid (s : State) : Prop where
  physical : Chain s.mem s.head s.stack
  history : s.seen ++ s.localQ ++ s.stack.reverse = s.sent
  occupied : ∀ p ∈ s.sent, s.mem p.ticket ≠ none
  unique : (s.sent.map Entry.ticket).Nodup
  capacity : s.sent.length ≤ bound
  token : s.wake = owner s.stack
  balance : s.arrivals = s.cuts + s.wake.toList.length

theorem start_ok : Valid {} := by
  constructor
  · exact .empty
  all_goals simp [owner]

def publish (s : State) (e : Entry) : State :=
  {s with
    mem := put s.mem e s.head
    head := e.ticket
    wake := if s.head = 0 then some e.ticket else s.wake
    arrivals := if s.head = 0 then s.arrivals+1 else s.arrivals
    stack := e::s.stack
    sent := s.sent ++ [e]}

structure Ready (s : State) (e : Entry) : Prop where
  positive : e.ticket ≠ 0
  bounded : e.ticket ≤ bound
  unused : s.mem e.ticket = none
  room : s.sent.length < bound

def cas (s : State) (expected : Nat) (e : Entry) :=
  if s.head = expected then publish s e else s

theorem retry (s : State) (expected : Nat) (e : Entry) (changed : s.head ≠ expected) :
    cas s expected e = s := by simp [cas,changed]

theorem notify {s : State} (v : Valid s) (e : Entry) :
    (publish s e).wake = owner (e::s.stack) ∧
    (publish s e).arrivals = s.cuts + (publish s e).wake.toList.length := by
  have h := v.physical
  have t := v.token
  have b := v.balance
  simp only [publish]
  generalize s.head = i at h ⊢
  generalize s.stack = xs at h t ⊢
  cases h with
  | empty =>
    simp [owner] at t
    simp [t] at b
    simp [b, owner]
  | @cons y next ys pos _ _ =>
    simp [pos, owner_preserved, t, b]

theorem fresh_id {s : State} {e : Entry} (v : Valid s) (r : Ready s e) :
    e.ticket ∉ s.sent.map Entry.ticket := by
  intro h
  obtain ⟨p,hp,eq⟩ := List.mem_map.mp h
  exact v.occupied p hp (eq.symm ▸ r.unused)

theorem publish_ok {s : State} {e : Entry} (v : Valid s) (r : Ready s e) :
    Valid (publish s e) := by
  constructor
  · exact .cons r.positive (by simp [publish, put]) (fresh_update v.physical e r.unused s.head)
  · simp [publish, ←List.append_assoc, v.history]
  · intro p hp
    simp only [publish, List.mem_append, List.mem_singleton] at hp
    rcases hp with a | a
    · simp only [publish, put]
      split
      · simp
      · exact v.occupied p a
    · subst p
      simp [publish, put]
  · simp only [publish, List.map_append, List.map_singleton]
    simp [List.nodup_append, v.unique]
    intro a ha eq
    exact fresh_id v r (List.mem_map.mpr ⟨a,ha,eq⟩)
  · simpa [publish] using Nat.succ_le_of_lt r.room
  · exact (notify v e).1
  · exact (notify v e).2

theorem cas_ok {s : State} {e : Entry} (v : Valid s) (r : Ready s e) (seen : Nat) :
    Valid (cas s seen e) := by
  unfold cas
  split
  · exact publish_ok v r
  · exact v

theorem drained {s : State} (v : Valid s) :
    readBatch s.mem bound s.head [] = some s.stack.reverse := by
  have cap := v.capacity
  rw [←v.history, List.length_append, List.length_reverse] at cap
  exact (by simpa using reverse_chain v.physical [] bound (by omega))

def detach (s : State) (batch : List Entry) : State :=
  {s with head := 0, wake := none, cuts := s.cuts+1, stack := [], localQ := batch}

-- Receiving a doorbell requires exactly the single pending wake obligation.
-- Other producers may have appended after it was signalled.
def receive (s : State) (ticket : Nat) : Option State :=
  if s.localQ.isEmpty && s.wake == some ticket && s.head != 0 then
    (readBatch s.mem bound s.head []).map (detach s)
  else none

theorem receive_shape {s t : State} (v : Valid s) (ticket : Nat)
    (h : receive s ticket = some t) :
    s.localQ = [] ∧ s.wake = some ticket ∧ s.head ≠ 0 ∧ t = detach s s.stack.reverse := by
  simpa [receive, drained v, Option.ite_none_right_eq_some, and_assoc, eq_comm (a := t)]
    using h

theorem receive_ok {s t : State} (v : Valid s) (ticket : Nat)
    (h : receive s ticket = some t) : Valid t := by
  obtain ⟨empty, wake, _, rfl⟩ := receive_shape v ticket h
  constructor
  · exact .empty
  · simpa [detach,empty] using v.history
  · exact v.occupied
  · exact v.unique
  · exact v.capacity
  · rfl
  · simpa [detach,wake] using v.balance

-- A consumer extracts exactly one word when the unchanged validation accepts.
-- A false test rejects this attempt. Approval is never inferred from a wake.
def next (s : State) (ok : UInt32 → Bool) : Option State :=
  match s.localQ with
  | [] => none
  | e :: tail => if ok e.word then some {s with localQ := tail, seen := s.seen ++ [e]} else none

theorem next_shape {s t : State} (ok : UInt32 → Bool) (h : next s ok = some t) :
    ∃ e tail, s.localQ = e::tail ∧ ok e.word = true ∧
      t = {s with localQ := tail, seen := s.seen ++ [e]} := by
  unfold next at h
  split at h
  · cases h
  · rename_i e tail q
    split at h
    · exact ⟨e,tail,q,by assumption,(Option.some.inj h).symm⟩
    · cases h

theorem next_ok {s t : State} (v : Valid s) (ok : UInt32 → Bool)
    (h : next s ok = some t) : Valid t := by
  obtain ⟨e,tail,q,_,rfl⟩ := next_shape ok h
  refine ⟨v.physical,?_,v.occupied,v.unique,v.capacity,v.token,v.balance⟩
  simpa [q] using v.history

-- These are the linearization points of the shared queue. Reservation,
-- failed CAS, ordinary transport and unsuccessful notification are stutters.
inductive Run : State → Prop
  | start : Run {}
  | push {s : State} {e : Entry} : Run s → Ready s e → Run (publish s e)
  | take {s t : State} {i : Nat} : Run s → receive s i = some t → Run t
  | pass {s t : State} {ok : UInt32 → Bool} : Run s → next s ok = some t → Run t

theorem invariant {s : State} (r : Run s) : Valid s := by
  induction r with
  | start => exact start_ok
  | push _ h ih => exact publish_ok ih h
  | take _ h ih => exact receive_ok ih _ h
  | pass _ h ih => exact next_ok ih _ h

theorem conservation {s : State} (r : Run s) :
    s.seen ++ s.localQ ++ s.stack.reverse = s.sent ∧
    (s.sent.map Entry.ticket).Nodup := ⟨(invariant r).history, (invariant r).unique⟩

theorem empty_chain {m : Pool} {i : Nat} {xs : List Entry}
    (h : Chain m i xs) (empty : i = 0) : xs = [] := by
  cases h with
  | empty => rfl
  | cons pos => contradiction

theorem exactly_once {s : State} (r : Run s) (empty : s.head = 0)
    (done : s.localQ = []) : s.seen = s.sent ∧ (s.seen.map Entry.ticket).Nodup := by
  have chain := (invariant r).physical
  have no : s.stack = [] := empty_chain chain empty
  have eq : s.seen = s.sent := by simpa [done, no] using (invariant r).history
  exact ⟨eq,by rw [eq]; exact (invariant r).unique⟩

theorem wake_balance {s : State} (r : Run s) :
    s.arrivals = s.cuts + (owner s.stack).toList.length := by
  rw [←(invariant r).token]
  exact (invariant r).balance

theorem one_pending {s : State} (r : Run s) :
    s.cuts ≤ s.arrivals ∧ s.arrivals ≤ s.cuts+1 := by
  rw [wake_balance r]
  cases owner s.stack <;> simp

theorem no_reuse {s : State} {e : Entry} (r : Run s) (sent : e ∈ s.sent)
    (x : Entry) (same : x.ticket = e.ticket) : ¬ Ready s x := by
  intro fresh
  exact (invariant r).occupied e sent (same ▸ fresh.unused)

theorem after_exchange {s t : State} {e : Entry} (r : Run s)
    (ticket : Nat) (cut : receive s ticket = some t) :
    cas t s.head e = t := by
  obtain ⟨_,_,ne,rfl⟩ := receive_shape (invariant r) ticket cut
  exact retry _ _ _ (Ne.symm ne)

theorem pending_after_exchange {s t : State} {e : Entry} (r : Run s)
    (ticket : Nat) (cut : receive s ticket = some t) :
    (publish t e).wake = some e.ticket ∧ (publish t e).localQ = s.stack.reverse := by
  obtain ⟨_,_,_,rfl⟩ := receive_shape (invariant r) ticket cut
  simp [detach,publish]

theorem no_steal {s t : State} (r : Run s) (ticket : Nat)
    (cut : receive s ticket = some t) : s.wake = some ticket ∧ t.stack = [] ∧
      t.localQ = s.stack.reverse ∧ t.mem = s.mem := by
  obtain ⟨_,wake,_,rfl⟩ := receive_shape (invariant r) ticket cut
  exact ⟨wake, rfl, rfl, rfl⟩


-- Ticket reservation is independent of successful insertion. Saturation
-- sends the same word down the original pipe without editing the stack.
inductive Route where
  | fallback (word : UInt32)
  | reserve (entry : Entry)
  | retry
  deriving DecidableEq

def request (count expected : Nat) (word : UInt32) : Route :=
  if expected ≥ bound then .fallback word
  else if count = expected then .reserve ⟨expected+1, word⟩ else .retry

theorem reservation {count expected : Nat} {word : UInt32} {e : Entry}
    (h : request count expected word = .reserve e) :
    e.ticket = count+1 ∧ e.ticket ≤ bound ∧ e.word = word := by
  unfold request at h
  split at h
  · cases h
  split at h
  · cases h
    rename_i hlt eq
    subst count
    exact ⟨rfl,by exact Nat.succ_le_of_lt (Nat.lt_of_not_ge hlt),rfl⟩
  · cases h

theorem separated {c d a b : Nat} {w x : UInt32} {e f : Entry}
    (first : request c a w = .reserve e) (later : request d b x = .reserve f)
    (inc : c < d) : e.ticket < f.ticket := by
  rw [(reservation first).1,(reservation later).1]
  omega

theorem exhausted (count : Nat) (word : UInt32) (h : count ≥ bound) :
    request count count word = .fallback word := by simp [request,h]

-- The concrete reader has additional checks on tickets, row count and
-- word format. Any failure rejects the whole batch before exposure.
def admissible (tickets issued : Nat) (e : Entry) : Bool :=
  decide (0 < e.ticket) && decide (e.ticket ≤ bound) &&
  decide (e.ticket ≤ tickets) && (e.word &&& 3 != 0) &&
  ((e.word >>> 2) &&& 3 != 3) && decide ((e.word >>> 4).toNat < issued)

def checkAll (tickets issued : Nat) (batch : List Entry) : Bool :=
  decide (0 < issued) && decide (issued ≤ bound) && !batch.isEmpty &&
  batch.all (admissible tickets issued)

def checked (s : State) (ticket tickets issued : Nat) : Option State :=
  (receive s ticket).bind fun t =>
    if checkAll tickets issued t.localQ then some t else none

theorem authorized {s t : State} {i n k : Nat} (h : checked s i n k = some t) :
    receive s i = some t ∧ checkAll n k t.localQ = true := by
  unfold checked at h
  cases hh : receive s i with
  | none => simp [hh] at h
  | some a =>
    rw [hh,Option.bind_some] at h
    split at h
    · cases h
      exact ⟨rfl,by assumption⟩
    · cases h

theorem whole_batch {s t : State} {i n k : Nat} (r : Run s)
    (h : checked s i n k = some t) : Run t ∧
    t.localQ = s.stack.reverse ∧ ∀ e ∈ t.localQ, admissible n k e = true := by
  obtain ⟨a,b⟩ := authorized h
  exact ⟨.take r a,(no_steal r i a).2.2.1,
    List.all_eq_true.mp (Bool.and_eq_true_iff.mp b).2⟩

theorem no_partial {s : State} (r : Run s) (i n k : Nat) (e : Entry)
    (member : e ∈ s.stack) (bad : admissible n k e = false) : checked s i n k = none := by
  cases he : checked s i n k with
  | none => rfl
  | some t =>
    obtain ⟨_,q,all⟩ := whole_batch r he
    rw [q] at all
    have := all e (by simpa using member)
    simp [bad] at this

def validNow (active : Bool) (now deadline issued : Nat)
    (seen : Nat → Bool) (w : UInt32) : Bool :=
  let id := (w >>> 4).toNat
  active && decide (now < deadline) && decide (id < bound) && (w &&& 3 != 0) &&
  !seen id && decide (id < issued)

theorem per_word {s t : State} (active : Bool) (now deadline issued : Nat)
    (seen : Nat → Bool) (h : next s (validNow active now deadline issued seen) = some t) :
    ∃ e tail, s.localQ = e::tail ∧ t.seen = s.seen ++ [e] ∧
      active = true ∧ now < deadline ∧ (e.word >>> 4).toNat < bound ∧
      (e.word &&& 3) ≠ 0 ∧ seen (e.word >>> 4).toNat = false ∧
      (e.word >>> 4).toNat < issued := by
  obtain ⟨e,tail,q,ok,rfl⟩ := next_shape _ h
  refine ⟨e,tail,q,rfl,?_⟩
  simpa [validNow,and_assoc] using ok

def a : Entry := ⟨2,17⟩
def b : Entry := ⟨1,33⟩
def c : Entry := ⟨3,49⟩
def two := publish (publish {} a) b
def taken := detach two [a,b]

theorem order_counterexample :
    readBatch two.mem 2 two.head [] = some [a,b] ∧
    two.stack ≠ [a,b] ∧ two.stack.reverse ≠ [b,a] := by decide

theorem wake_counterexample :
    two.arrivals = 1 ∧ two.wake = some a.ticket ∧ two.head ≠ a.ticket ∧
    (publish taken c).arrivals = 2 ∧ (publish taken c).wake = some c.ticket := by decide

theorem stale_counterexample :
    (cas taken b.ticket c).head = 0 ∧ (publish taken c).head ≠ 0 ∧
    (readBatch (put taken.mem c b.ticket) 3 c.ticket []) = some [a,b,c] ∧
    (readBatch (publish taken c).mem 3 c.ticket []) = some [c] := by decide

theorem reuse_counterexample :
    let alias : Entry := ⟨a.ticket, 49⟩
    readBatch (put two.mem alias two.head) 3 alias.ticket [] = none ∧
    readBatch two.mem 2 two.head [] = some [a,b] := by decide

theorem boundary_counterexample :
    request 8191 8191 17 = .reserve ⟨8192,17⟩ ∧ request 8192 8192 17 = .fallback 17 ∧
    request 2 1 17 = .retry ∧ readBatch two.mem 1 two.head [] = none ∧
    readBatch two.mem 3 3 [] = none := by decide

theorem format_counterexample :
    checkAll 2 3 [a,b] = true ∧ checkAll 2 2 [a,b] = false ∧
    checkAll 1 3 [a,b] = false ∧ checkAll 2 3 [] = false ∧
    checkAll 2 3 [a,⟨1,32⟩] = false ∧ checkAll 2 3 [a,⟨1,45⟩] = false ∧
    checkAll 2 8193 [a] = false ∧ checkAll 8193 3 [⟨8193,17⟩] = false := by decide

theorem deadline_counterexample :
    validNow true 3 4 2 (fun _ => false) 17 = true ∧
    validNow false 3 4 2 (fun _ => false) 17 = false ∧
    validNow true 4 4 2 (fun _ => false) 17 = false ∧
    validNow true 3 4 2 (fun _ => true) 17 = false ∧
    validNow true 3 4 1 (fun _ => false) 17 = false := by decide

theorem overtaking_counterexample :
    (receive (publish taken c) c.ticket).isSome = false ∧
    (receive two b.ticket).isSome = false ∧ (receive two a.ticket).isSome = true ∧
    (next taken (fun _ => false)).isSome = false := by decide


run_cmd do
  let thms := [
    ``fresh_update, ``reverse_chain, ``owner_nonempty,
    ``owner_preserved, ``start_ok, ``retry,
    ``notify, ``fresh_id, ``publish_ok,
    ``cas_ok, ``drained, ``receive_shape,
    ``receive_ok, ``next_shape, ``next_ok,
    ``invariant, ``conservation, ``empty_chain,
    ``exactly_once, ``wake_balance, ``one_pending,
    ``no_reuse, ``after_exchange, ``pending_after_exchange,
    ``no_steal, ``reservation, ``separated,
    ``exhausted, ``authorized, ``whole_batch,
    ``no_partial, ``per_word, ``order_counterexample,
    ``wake_counterexample, ``stale_counterexample, ``reuse_counterexample,
    ``boundary_counterexample, ``format_counterexample, ``deadline_counterexample,
    ``overtaking_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveMail: audited {thms.length} theorems"
end Fire.LiveMail
