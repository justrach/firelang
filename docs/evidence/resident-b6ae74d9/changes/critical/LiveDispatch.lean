import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveDispatch

def slots := 8192
def leaves := 15

-- The two lengths model posted and claimed. The ghost log is in successful
-- CAS order. Each element records (row, worker), regardless of completion.
structure Queue where
  ids : List Nat := []
  grants : List (Nat × Nat) := []

def appendable (ids : List Nat) (row : Nat) : Bool :=
  ids.length < slots && row < slots &&
    match ids.getLast? with
    | none => true
    | some last => last < row

def publish (q : Queue) (row : Nat) : Queue :=
  { q with ids := q.ids ++ [row] }

def grant (q : Queue) (row worker : Nat) : Queue :=
  { q with grants := q.grants ++ [(row, worker)] }

-- The end sampled by the reader may lag current posted. Its upper bound
-- follows from append-only publication. A stale expected loses the CAS.
def cas (q : Queue) (expected sampled : Nat) : Option Nat :=
  if expected = q.grants.length ∧ expected < sampled ∧ sampled ≤ q.ids.length
  then q.ids[expected]? else none

-- eligible is fixed by the issuer outside the transport. An omitted local
-- result cannot enter this queue. Only state-changing operations appear.
inductive Run (eligible : Nat → Prop) : Queue → Prop where
  | init : Run eligible {}
  | post {q row} : Run eligible q → eligible row → appendable q.ids row →
      Run eligible (publish q row)
  | win {q expected sampled row worker} : Run eligible q → worker < leaves →
      cas q expected sampled = some row → Run eligible (grant q row worker)

structure Valid (eligible : Nat → Prop) (q : Queue) : Prop where
  capacity : q.ids.length ≤ slots
  issued : ∀ row ∈ q.ids, row < slots ∧ eligible row
  sorted : q.ids.Pairwise (· < ·)
  bound : q.grants.length ≤ q.ids.length
  fifo : q.grants.map Prod.fst = q.ids.take q.grants.length

theorem checked_last {ids : List Nat} {row : Nat} (hs : ids.Pairwise (· < ·))
    (ok : appendable ids row) :
    ids.length < slots ∧ row < slots ∧ ∀ old ∈ ids, old < row := by
  simp only [appendable, Bool.and_eq_true, decide_eq_true_eq] at ok
  refine ⟨ok.1.1, ok.1.2, ?_⟩
  have tail := ok.2
  cases h : ids.getLast? with
  | none => simp [List.getLast?_eq_none_iff.mp h]
  | some last =>
    have hlt : last < row := by simpa [h] using tail
    obtain ⟨xs, rfl⟩ := List.getLast?_eq_some_iff.mp h
    have cross := (List.pairwise_append.mp hs).2.2
    intro old mem
    rcases List.mem_append.mp mem with hl | hr
    · exact Nat.lt_trans (cross old hl last (by simp)) hlt
    · rwa [List.mem_singleton.mp hr]

variable {eligible : Nat → Prop} {q : Queue} {expected sampled row worker : Nat}

theorem stable_id (h : row < q.ids.length) (later : Nat) :
    (publish q later).ids[row]? = q.ids[row]? :=
  List.getElem?_append_left h

theorem cas_shape (win : cas q expected sampled = some row) :
    expected = q.grants.length ∧ expected < sampled ∧ sampled ≤ q.ids.length ∧
    q.ids[expected]? = some row := by
  unfold cas at win
  split at win
  · rename_i ok
    exact ⟨ok.1, ok.2.1, ok.2.2, win⟩
  · contradiction

theorem invariant (run : Run eligible q) : Valid eligible q := by
  induction run with
  | init => constructor <;> simp [slots]
  | @post q row _ issued ok ih =>
    obtain ⟨space, small, newer⟩ := checked_last ih.sorted ok
    constructor
    · simpa [publish] using Nat.succ_le_of_lt space
    · intro id mem
      rcases List.mem_append.mp mem with old | last
      · exact ih.issued id old
      · rw [List.mem_singleton.mp last]
        exact ⟨small, issued⟩
    · exact List.pairwise_append.mpr ⟨ih.sorted, by simp, by simpa using newer⟩
    · simpa [publish] using Nat.le_succ_of_le ih.bound
    · exact ih.fifo.trans (List.take_append_of_le_length ih.bound).symm
  | @win q expected sampled row worker _ _ won ih =>
    obtain ⟨rfl, before, published, read⟩ := cas_shape won
    refine ⟨ih.capacity, ih.issued, ih.sorted, ?_, ?_⟩
    · simpa [grant] using Nat.succ_le_of_lt (Nat.lt_of_lt_of_le before published)
    · simp [grant, ih.fifo, List.take_add_one, read]

theorem published_before_grant (run : Run eligible q) (won : cas q expected sampled = some row) :
    expected < sampled ∧ row < slots ∧ eligible row := by
  obtain ⟨_, before, _, read⟩ := cas_shape won
  exact ⟨before, (invariant run).issued row (List.mem_of_getElem? read)⟩

theorem claim_if_visible (run : Run eligible q) (visible : q.grants.length < sampled)
    (bounded : sampled ≤ q.ids.length) :
    ∃ id, cas q q.grants.length sampled = some id ∧ eligible id := by
  have avail := Nat.lt_of_lt_of_le visible bounded
  have win : cas q q.grants.length sampled = some q.ids[q.grants.length] := by
    simp [cas, visible, bounded, avail]
  exact ⟨_, win, (published_before_grant run win).2.2⟩

theorem monotone_claims (run : Run eligible q) :
    q.grants.Pairwise (fun x y => x.1 < y.1) := by
  apply (List.pairwise_map (f := @Prod.fst Nat Nat) (R := (· < ·))).mp
  rw [(invariant run).fifo]
  exact (invariant run).sorted.take

theorem unique_owner (run : Run eligible q) {a b : Nat}
    (ha : (row, a) ∈ q.grants) (hb : (row, b) ∈ q.grants) : a = b := by
  obtain ⟨i, hi, ei⟩ := List.getElem_of_mem ha
  obtain ⟨j, hj, ej⟩ := List.getElem_of_mem hb
  have lt := List.pairwise_iff_getElem.mp (monotone_claims run)
  rcases Nat.lt_trichotomy i j with h | rfl | h
  · have bad := lt i j hi hj h
    simp [ei, ej] at bad
  · exact (Prod.mk.inj (ei.symm.trans ej)).2
  · have bad := lt j i hj hi h
    simp [ei, ej] at bad

theorem only_issued (run : Run eligible q) (got : (row, worker) ∈ q.grants) :
    row < slots ∧ eligible row := by
  have mem : row ∈ q.grants.map Prod.fst := List.mem_map.mpr ⟨_, got, rfl⟩
  rw [(invariant run).fifo] at mem
  exact (invariant run).issued row (List.mem_of_mem_take mem)

theorem no_duplicate_claim (run : Run eligible q) : (q.grants.map Prod.fst).Nodup := by
  rw [(invariant run).fifo]
  exact (invariant run).sorted.take.imp (fun h => Nat.ne_of_lt h)

theorem drained (run : Run eligible q) (empty : q.grants.length = q.ids.length) :
    q.grants.map Prod.fst = q.ids := by
  rw [(invariant run).fifo, empty, List.take_length]

theorem stale_cas (won : cas q expected sampled = some row) (later : Nat) :
    cas (grant q row worker) expected later = none := by
  simp [cas, grant, (cas_shape won).1]

-- written and received are ghost counts of successful one-byte I/O.
-- They distinguish a reserved byte from a written byte, and a read byte
-- from an acknowledged one. The writer can have one write in progress.
structure Wire where
  posted : Nat := 0
  emitted : Nat := 0
  written : Nat := 0
  received : Nat := 0
  consumed : Nat := 0

def Wire.balanced (w : Wire) : Prop :=
  w.posted ≤ slots ∧ w.emitted ≤ w.posted ∧
  w.written ≤ w.emitted ∧ w.emitted ≤ w.written + 1 ∧
  w.received ≤ w.written ∧ w.consumed ≤ w.received ∧
  w.emitted - w.consumed ≤ leaves

def wantsHint (sleepers sent used : Nat) : Prop :=
  0 < sleepers ∧ sent - used < leaves

-- The wire projects away the identities and ordering of jobs. Only one
-- writer. A consume can intervene between its sample and reservation.
inductive Traffic : Wire → Prop where
  | init : Traffic {}
  | post {w} : Traffic w → w.posted < slots →
      Traffic { w with posted := w.posted + 1 }
  | reserve {w sleepers used} : Traffic w → w.emitted = w.written →
      w.emitted < w.posted → used ≤ w.consumed → wantsHint sleepers w.emitted used →
      Traffic { w with emitted := w.emitted + 1 }
  | write {w} : Traffic w → w.emitted = w.written + 1 →
      Traffic { w with written := w.written + 1 }
  | cancel {w} : Traffic w → w.emitted = w.written + 1 →
      Traffic { w with emitted := w.written }
  | read {w} : Traffic w → w.received < w.written →
      Traffic { w with received := w.received + 1 }
  | ack {w} : Traffic w → w.consumed < w.received →
      Traffic { w with consumed := w.consumed + 1 }

theorem accounting {w : Wire} (t : Traffic w) : w.balanced := by
  induction t <;> simp only [Wire.balanced, wantsHint] at * <;> omega

theorem bounded_pipe {w : Wire} (t : Traffic w) :
    w.written - w.received ≤ leaves ∧ w.emitted - w.consumed ≤ leaves ∧
    w.consumed ≤ w.emitted ∧ w.emitted ≤ w.posted := by
  have h := accounting t
  unfold Wire.balanced at h
  omega

theorem rollback_safe {w : Wire} (t : Traffic w) (pending : w.emitted = w.written + 1) :
    w.consumed ≤ w.emitted - 1 ∧
    ({ w with emitted := w.emitted - 1 } : Wire).balanced := by
  have h := accounting (Traffic.cancel t pending)
  simp only [Wire.balanced] at *
  omega

-- A waiter remains registered through the writer's sleepers load when
-- considering the case where it is still trying to sleep. The two SC
-- visibility assumptions relate event times to the sampled counters.
theorem recheck_window {arm probe publication poll ticket seen sleepers sent used : Nat}
    (armed : arm < probe) (polled : publication < poll)
    (visible : publication < probe → ticket < seen)
    (registered : arm < poll → 0 < sleepers)
    (bounded : sent - used ≤ leaves) :
    ticket < seen ∨ (0 < sleepers ∧
      (wantsHint sleepers sent used ∨ sent - used = leaves)) := by
  by_cases early : publication < probe
  · exact .inl (visible early)
  · have waiting := registered (by omega)
    unfold wantsHint
    omega

-- In the visible case a recheck can observe 'empty' only if the sampled
-- claimed position has already passed this ticket, possibly via a peer.
theorem visible_empty {ticket seen next : Nat}
    (visible : ticket < seen) (miss : next = seen) : ticket < next := by omega

-- The wake channel returns no replies. EOF requests one last claim. A
-- valid byte with a successful acknowledgement only restarts the loop.
inductive Read where
  | byte (value : Nat) (acked : Bool)
  | eof
  | error

inductive Action where
  | stop
  | retry
  | job (id : Nat)
  deriving DecidableEq

def afterRead (r : Read) (q : Queue) (expected sampled : Nat) : Action :=
  match r with
  | .error => .stop
  | .byte v acked => if v = 1 ∧ acked then .retry else .stop
  | .eof =>
    match cas q expected sampled with
    | some id => .job id
    | none => .stop

theorem read_requires_claim {r : Read}
    (got : afterRead r q expected sampled = .job row) :
    r = .eof ∧ cas q expected sampled = some row := by
  cases r with
  | error => contradiction
  | byte =>
    simp only [afterRead] at got
    split at got <;> contradiction
  | eof =>
    simp only [afterRead] at got
    split at got
    · rename_i id found
      exact ⟨rfl, by rwa [← Action.job.inj got]⟩
    · contradiction

theorem failed_read_closed :
    afterRead .error q expected sampled = .stop ∧
    afterRead (.byte 1 false) q expected sampled = .stop := by
  simp [afterRead]

theorem failed_hint_keeps_publication (run : Run eligible q)
    (issued : eligible row) (ok : appendable q.ids row) (noBacklog : q.grants.length = q.ids.length) :
    afterRead .eof (publish q row) q.grants.length (q.ids.length + 1) = .job row ∧
    Run eligible (publish q row) := by
  refine ⟨?_, Run.post run issued ok⟩
  simp [afterRead, cas, publish, noBacklog]

-- Negative examples distinguish dense slot indices from sparse IDs,
-- competing consumers, byte receipt from authority, and an unarmed gap.
theorem gap_counterexample :
    cas { ids := [2, 9], grants := [(2, 0)] } 1 2 = some 9 ∧
    cas { ids := [2, 9], grants := [(2, 0)] } 1 2 ≠ some 3 := by decide

theorem order_counterexample :
    appendable [2, 9] 9 = false ∧ appendable [2, 9] 7 = false ∧
    appendable [] 8192 = false := by decide

theorem ownership_counterexample :
    ¬Run (fun _ => True) { ids := [2, 9], grants := [(2, 0), (2, 1)] } := by
  intro bad
  have h : 0 = 1 := unique_owner (row := 2) bad (by simp) (by simp)
  contradiction

theorem skipped_row_counterexample :
    ¬Run (fun id => id ≠ 3) { ids := [2, 9], grants := [(2, 0), (3, 1)] } := by
  intro bad
  exact (only_issued (row := 3) (worker := 1) bad (by simp)).2 rfl

theorem stale_counterexample :
    cas { ids := [2, 9], grants := [(2, 0)] } 0 2 = none ∧
    cas { ids := [2, 9], grants := [(2, 0)] } 1 1 = none := by decide

theorem byte_counterexample :
    afterRead (.byte 1 true) { ids := [1] } 0 1 = .retry ∧
    afterRead (.byte 2 true) { ids := [2] } 0 1 = .stop ∧
    afterRead .eof {} 0 0 = .stop := by decide

theorem overflow_counterexample :
    ¬wantsHint 1 17 2 ∧ ¬Wire.balanced
      { posted := 18, emitted := 18, written := 17, received := 2, consumed := 2 } := by
  unfold wantsHint Wire.balanced leaves
  decide

-- Without the second check the first sample can precede both publication
-- and registration, while the writer observes zero sleepers.
theorem missed_wake_counterexample :
    ∃ first publication poll arm : Nat, first < publication ∧ publication < poll ∧
      poll < arm ∧ ¬publication < first ∧ ¬arm < poll := by
  exact ⟨0, 1, 2, 3, by decide⟩

run_cmd do
  let thms := [
    ``checked_last, ``stable_id, ``cas_shape, ``invariant,
    ``published_before_grant, ``claim_if_visible, ``monotone_claims,
    ``unique_owner, ``only_issued, ``no_duplicate_claim, ``drained,
    ``stale_cas, ``accounting, ``bounded_pipe, ``rollback_safe,
    ``recheck_window, ``visible_empty, ``read_requires_claim,
    ``failed_read_closed, ``failed_hint_keeps_publication,
    ``gap_counterexample, ``order_counterexample, ``ownership_counterexample,
    ``skipped_row_counterexample, ``stale_counterexample, ``byte_counterexample,
    ``overflow_counterexample, ``missed_wake_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveDispatch: audited {thms.length} theorems"
end Fire.LiveDispatch
