import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.HeteroSync

/-! Queue-level DAG event tokens (`op = 5`) and cross-engine GPU <-> ANE synchronization in
`runtime/sys_metal_queue.m`, `runtime/sys_metal_graph.m`, and `runtime/sys_metal_ane.m`.

`Metal.execBatch` encodes four event sub-operations under `op = 5`:
  0 = RECORD_TOKEN(slot)     commits any open CB and stores `event_tokens[slot] = c->seq`
  1 = WAIT_TOKEN(slot)       commits any open CB and raises `pending_wait_seq = max(pending_wait_seq, tok)`
  2 = HOST_WAIT_TOKEN(slot)  waits on the host only up to `event_tokens[slot]`, leaving later CBs in flight
  3 = WAIT_ANE(job_h)        commits any open CB and schedules `[queue waitForEvent:done_event value:job_h]`
                             without forcing `c->ordered = 1` unless `BARRIER_POST` is set

`fire_metal_commit` waits on `max(pending_wait_seq, c->seq)` when `c->ordered` is set and otherwise
on `pending_wait_seq`, then commits the CB, signals `++c->seq`, and clears `pending_wait_seq`.
`fire_sys_metal_ane_submit` with `wait_gpu != 0` commits any open CB (marking `ordered = true`),
records the ANE job waiting on `c->seq`, and signals `done_event` only once `done_seq` advances.

This is a hand-written model of the Metal 4 command-queue + ANE state machine: it assumes
`MTL4CommandQueue` honors `waitForEvent` / `signalEvent` ordering and that 64-bit sequence numbers
do not wrap.

`mergeMax`, `commitOnWait`, and `checkValid` are all `true` in the runtime. Under `(true, true, true)`,
`Fine` proves that `DroppedDep`, `MisorderedOpenCb`, and `AcceptedInvalidSlot` are unreachable, and
that both the GPU-GPU and cross-engine GPU<->ANE wait graphs are strictly acyclic. Flipping any one
of the three flags admits a concrete reachable counterexample satisfying the corresponding bad state. -/

structure CommitRec where
  id : Nat
  waitGpu : Nat
  waitAne : Nat
  reqGpu : Nat -- ghost: exact `max` of all tokens waited on before this CB committed
  deriving DecidableEq, Repr

structure AneJob where
  id : Nat
  waitGpu : Nat -- GPU seq that `aneSubmit(..., wait_gpu=1)` waits on, or 0
  deriving DecidableEq, Repr

structure State where
  seq : Nat
  openCb : Bool
  ordered : Bool
  pendingWait : Nat
  reqGpu : Nat          -- ghost: true semantic max of waited tokens since last commit
  tokens : Nat → Option Nat
  aneSeq : Nat
  aneWait : Nat
  gpuDone : Nat
  aneDone : Nat
  commits : List CommitRec
  aneJobs : List AneJob
  misordered : Bool     -- ghost: true if `WAIT_TOKEN` ran while `openCb = true` without committing
  invalidWait : Bool    -- ghost: true if `WAIT_TOKEN` accepted an unrecorded slot

def set {α : Type} (f : Nat → α) (i : Nat) (v : α) : Nat → α :=
  fun j => if j = i then v else f j

def start : State :=
  ⟨0, false, false, 0, 0, fun _ => none, 0, 0, 0, 0, [], [], false, false⟩

/-- Commit the currently open command buffer, if any, matching `fire_metal_commit`
followed by `if (flags & BARRIER_POST) c->ordered = 1`. -/
def commitOpen (s : State) (postOrd : Bool) : State :=
  if s.openCb then
    let w := if s.ordered then max s.pendingWait s.seq else s.pendingWait
    { s with
      seq := s.seq + 1
      openCb := false
      ordered := postOrd
      pendingWait := 0
      reqGpu := 0
      commits := ⟨s.seq + 1, w, s.aneWait, s.reqGpu⟩ :: s.commits }
  else
    { s with ordered := postOrd || s.ordered }

def applyWait (mergeMax : Bool) (cur tok : Nat) : Nat :=
  if mergeMax then max cur tok else tok

def afterRollover (s : State) : State :=
  { commitOpen s true with openCb := true }

def afterRecord (s : State) (slot : Nat) (postOrd : Bool) : State :=
  let s1 := commitOpen s postOrd
  { s1 with tokens := set s1.tokens slot (some s1.seq) }

def afterWaitValid (mergeMax commitOnWait : Bool) (s : State) (tok : Nat) (postOrd : Bool) : State :=
  if commitOnWait then
    let s1 := commitOpen s postOrd
    { s1 with
      pendingWait := applyWait mergeMax s1.pendingWait tok
      reqGpu := max s1.reqGpu tok }
  else
    { s with
      ordered := postOrd || s.ordered
      pendingWait := applyWait mergeMax s.pendingWait tok
      reqGpu := max s.reqGpu tok
      misordered := s.misordered || s.openCb }

def afterWaitInvalid (mergeMax commitOnWait : Bool) (s : State) (postOrd : Bool) : State :=
  let s1 := afterWaitValid mergeMax commitOnWait s 0 postOrd
  { s1 with invalidWait := true }

/-- Models `fire_sys_metal_ane_submit`: when `waitGpu = true`, commits any open CB first
(preserving `ordered = true` if a CB was open) and creates a job waiting on the resulting `seq`. -/
def afterAneSubmit (s : State) (waitGpu : Bool) : State :=
  if waitGpu then
    let hadOpen := s.openCb
    let s1 := commitOpen s hadOpen
    { s1 with
      aneSeq := s1.aneSeq + 1
      aneJobs := ⟨s1.aneSeq + 1, s1.seq⟩ :: s1.aneJobs }
  else
    { s with
      aneSeq := s.aneSeq + 1
      aneJobs := ⟨s.aneSeq + 1, 0⟩ :: s.aneJobs }

def afterWaitAne (s : State) (job : Nat) (postOrd : Bool) : State :=
  let s1 := commitOpen s postOrd
  { s1 with aneWait := max s1.aneWait job }

/-- Models `fire_metal_settle` (`Metal.sync`): commits any open CB and advances `gpuDone` to `seq`,
clearing `pendingWait` and `reqGpu`. -/
def afterSettle (s : State) : State :=
  let s1 := commitOpen s false
  { s1 with gpuDone := s1.seq, pendingWait := 0, reqGpu := 0 }

inductive Step (mergeMax commitOnWait checkValid : Bool) (s : State) : State → Prop
  | encode :
      Step mergeMax commitOnWait checkValid s { s with openCb := true }
  | commit (postOrd : Bool) :
      s.openCb = true →
      Step mergeMax commitOnWait checkValid s (commitOpen s postOrd)
  | rollover :
      s.openCb = true →
      Step mergeMax commitOnWait checkValid s (afterRollover s)
  | recordToken (slot : Nat) (postOrd : Bool) :
      Step mergeMax commitOnWait checkValid s (afterRecord s slot postOrd)
  | waitTokenValid (slot tok : Nat) (postOrd : Bool) :
      s.tokens slot = some tok →
      Step mergeMax commitOnWait checkValid s (afterWaitValid mergeMax commitOnWait s tok postOrd)
  | waitTokenInvalid (slot : Nat) (postOrd : Bool) :
      checkValid = false →
      s.tokens slot = none →
      Step mergeMax commitOnWait checkValid s (afterWaitInvalid mergeMax commitOnWait s postOrd)
  | aneSubmit (waitGpu : Bool) :
      Step mergeMax commitOnWait checkValid s (afterAneSubmit s waitGpu)
  | waitAne (job : Nat) (postOrd : Bool) :
      0 < job → job ≤ s.aneSeq →
      Step mergeMax commitOnWait checkValid s (afterWaitAne s job postOrd)
  | gpuFinish (c : CommitRec) :
      c ∈ s.commits →
      c.id = s.gpuDone + 1 →
      c.waitGpu ≤ s.gpuDone →
      c.waitAne ≤ s.aneDone →
      Step mergeMax commitOnWait checkValid s { s with gpuDone := s.gpuDone + 1 }
  | aneFinish (j : AneJob) :
      j ∈ s.aneJobs →
      j.id = s.aneDone + 1 →
      j.waitGpu ≤ s.gpuDone →
      Step mergeMax commitOnWait checkValid s { s with aneDone := s.aneDone + 1 }
  | hostWait (slot tok : Nat) :
      s.tokens slot = some tok →
      tok ≤ s.gpuDone →
      Step mergeMax commitOnWait checkValid s s
  | settle :
      (∀ c, c ∈ s.commits → c.waitAne ≤ s.aneDone) →
      s.aneWait ≤ s.aneDone →
      Step mergeMax commitOnWait checkValid s (afterSettle s)

inductive Reach (mergeMax commitOnWait checkValid : Bool) : State → Prop
  | start : Reach mergeMax commitOnWait checkValid start
  | step {s s'} :
      Reach mergeMax commitOnWait checkValid s →
      Step mergeMax commitOnWait checkValid s s' →
      Reach mergeMax commitOnWait checkValid s'

/-! ### Bad-state predicates that the sound runtime rules out -/

def DroppedDep (s : State) : Prop :=
  ∃ c, c ∈ s.commits ∧ c.waitGpu < c.reqGpu

def MisorderedOpenCb (s : State) : Prop :=
  s.misordered = true

def AcceptedInvalidSlot (s : State) : Prop :=
  s.invalidWait = true

/-- Runtime invariant preserved by every transition under `(true, true, true)`. -/
structure Fine (s : State) : Prop where
  tokensLe : ∀ slot tok, s.tokens slot = some tok → tok ≤ s.seq
  pendingLe : s.pendingWait ≤ s.seq
  reqLePending : s.reqGpu ≤ s.pendingWait
  aneWaitLe : s.aneWait ≤ s.aneSeq
  gpuDoneLe : s.gpuDone ≤ s.seq
  aneDoneLe : s.aneDone ≤ s.aneSeq
  noMisorder : s.misordered = false
  noInvalid : s.invalidWait = false
  commitsWf : ∀ c, c ∈ s.commits →
    1 ≤ c.id ∧ c.id ≤ s.seq ∧ c.waitGpu < c.id ∧ c.reqGpu ≤ c.waitGpu ∧ c.waitAne ≤ s.aneSeq
  aneJobsWf : ∀ j, j ∈ s.aneJobs →
    1 ≤ j.id ∧ j.id ≤ s.aneSeq ∧ j.waitGpu ≤ s.seq
  crossAcyclic : ∀ c, c ∈ s.commits → ∀ j, j ∈ s.aneJobs →
    ¬ (j.id ≤ c.waitAne ∧ c.id ≤ j.waitGpu)

theorem commitOpen_fine {s : State} (h : Fine s) (postOrd : Bool) : Fine (commitOpen s postOrd) := by
  unfold commitOpen
  cases ho : s.openCb
  · simp only [Bool.false_eq_true, ↓reduceIte]
    exact ⟨h.tokensLe, h.pendingLe, h.reqLePending, h.aneWaitLe, h.gpuDoneLe, h.aneDoneLe,
      h.noMisorder, h.noInvalid, h.commitsWf, h.aneJobsWf, h.crossAcyclic⟩
  · simp only [↓reduceIte]
    refine ⟨?_, ?_, ?_, h.aneWaitLe, ?_, h.aneDoneLe, h.noMisorder, h.noInvalid, ?_, ?_, ?_⟩
    · intro slot tok ht
      dsimp only at ht ⊢
      have := h.tokensLe slot tok ht
      omega
    · dsimp only; omega
    · dsimp only; omega
    · dsimp only; have := h.gpuDoneLe; omega
    · intro c hc
      dsimp only at hc ⊢
      rcases List.mem_cons.1 hc with rfl | hm
      · dsimp only
        refine ⟨by omega, by omega, ?_, ?_, h.aneWaitLe⟩
        · cases s.ordered <;> simp only [Bool.false_eq_true, ↓reduceIte] <;> have := h.pendingLe <;> omega
        · cases s.ordered <;> simp only [Bool.false_eq_true, ↓reduceIte] <;> have := h.reqLePending <;> omega
      · obtain ⟨h1, h2, h3, h4, h5⟩ := h.commitsWf c hm
        exact ⟨h1, by omega, h3, h4, h5⟩
    · intro j hj
      dsimp only at hj ⊢
      obtain ⟨h1, h2, h3⟩ := h.aneJobsWf j hj
      exact ⟨h1, h2, by omega⟩
    · intro c hc j hj
      dsimp only at hc hj ⊢
      rcases List.mem_cons.1 hc with rfl | hm
      · dsimp only
        obtain ⟨_, _, hwg⟩ := h.aneJobsWf j hj
        omega
      · exact h.crossAcyclic c hm j hj

theorem fine_step {s s' : State} (h : Fine s) (st : Step true true true s s') : Fine s' := by
  cases st with
  | encode =>
    exact ⟨h.tokensLe, h.pendingLe, h.reqLePending, h.aneWaitLe, h.gpuDoneLe, h.aneDoneLe,
      h.noMisorder, h.noInvalid, h.commitsWf, h.aneJobsWf, h.crossAcyclic⟩
  | commit postOrd _ =>
    exact commitOpen_fine h postOrd
  | rollover _ =>
    have hc := commitOpen_fine h true
    exact ⟨hc.tokensLe, hc.pendingLe, hc.reqLePending, hc.aneWaitLe, hc.gpuDoneLe, hc.aneDoneLe,
      hc.noMisorder, hc.noInvalid, hc.commitsWf, hc.aneJobsWf, hc.crossAcyclic⟩
  | recordToken slot postOrd =>
    have hc := commitOpen_fine h postOrd
    unfold afterRecord
    dsimp only
    refine ⟨?_, hc.pendingLe, hc.reqLePending, hc.aneWaitLe, hc.gpuDoneLe, hc.aneDoneLe,
      hc.noMisorder, hc.noInvalid, hc.commitsWf, hc.aneJobsWf, hc.crossAcyclic⟩
    intro k tok ht
    by_cases e : k = slot
    · subst e; simp [set] at ht; dsimp only; omega
    · simp only [set, e, ↓reduceIte] at ht; exact hc.tokensLe k tok ht
  | waitTokenValid slot tok postOrd htok =>
    have hc := commitOpen_fine h postOrd
    have hle : tok ≤ (commitOpen s postOrd).seq := by
      have ht := h.tokensLe slot tok htok
      unfold commitOpen; cases s.openCb <;> simp <;> omega
    unfold afterWaitValid
    simp only [↓reduceIte, applyWait]
    refine ⟨hc.tokensLe, ?_, ?_, hc.aneWaitLe, hc.gpuDoneLe, hc.aneDoneLe,
      hc.noMisorder, hc.noInvalid, hc.commitsWf, hc.aneJobsWf, hc.crossAcyclic⟩
    · dsimp only; have := hc.pendingLe; omega
    · dsimp only; have := hc.reqLePending; omega
  | waitTokenInvalid _ _ no _ => cases no
  | aneSubmit waitGpu =>
    unfold afterAneSubmit
    cases waitGpu
    · simp only [Bool.false_eq_true, ↓reduceIte]
      refine ⟨h.tokensLe, h.pendingLe, h.reqLePending, by dsimp only; have := h.aneWaitLe; omega,
        h.gpuDoneLe, by dsimp only; have := h.aneDoneLe; omega, h.noMisorder, h.noInvalid, ?_, ?_, ?_⟩
      · intro c hc
        obtain ⟨h1, h2, h3, h4, h5⟩ := h.commitsWf c hc
        exact ⟨h1, h2, h3, h4, by dsimp only; omega⟩
      · intro j hj
        dsimp only at hj ⊢
        rcases List.mem_cons.1 hj with rfl | hm
        · dsimp only; omega
        · obtain ⟨h1, h2, h3⟩ := h.aneJobsWf j hm
          exact ⟨h1, by omega, h3⟩
      · intro c hc j hj
        dsimp only at hc hj ⊢
        rcases List.mem_cons.1 hj with rfl | hm
        · dsimp only
          obtain ⟨_, _, _, _, hwa⟩ := h.commitsWf c hc
          omega
        · exact h.crossAcyclic c hc j hm
    · simp only [↓reduceIte]
      have hc := commitOpen_fine h s.openCb
      refine ⟨hc.tokensLe, hc.pendingLe, hc.reqLePending, by dsimp only; have := hc.aneWaitLe; omega,
        hc.gpuDoneLe, by dsimp only; have := hc.aneDoneLe; omega, hc.noMisorder, hc.noInvalid, ?_, ?_, ?_⟩
      · intro c hcm
        obtain ⟨h1, h2, h3, h4, h5⟩ := hc.commitsWf c hcm
        exact ⟨h1, h2, h3, h4, by dsimp only; omega⟩
      · intro j hj
        dsimp only at hj ⊢
        rcases List.mem_cons.1 hj with rfl | hm
        · dsimp only; omega
        · obtain ⟨h1, h2, h3⟩ := hc.aneJobsWf j hm
          exact ⟨h1, by omega, h3⟩
      · intro c hcm j hj
        dsimp only at hcm hj ⊢
        rcases List.mem_cons.1 hj with rfl | hm
        · dsimp only
          obtain ⟨_, _, _, _, hwa⟩ := hc.commitsWf c hcm
          omega
        · exact hc.crossAcyclic c hcm j hm
  | waitAne job postOrd _ hle =>
    have hc := commitOpen_fine h postOrd
    have hseq : (commitOpen s postOrd).aneSeq = s.aneSeq := by
      unfold commitOpen; cases s.openCb <;> rfl
    unfold afterWaitAne
    dsimp only
    refine ⟨hc.tokensLe, hc.pendingLe, hc.reqLePending, ?_, hc.gpuDoneLe, hc.aneDoneLe,
      hc.noMisorder, hc.noInvalid, hc.commitsWf, hc.aneJobsWf, hc.crossAcyclic⟩
    dsimp only
    have := hc.aneWaitLe
    omega
  | gpuFinish c hc hid _ _ =>
    obtain ⟨_, hle, _, _, _⟩ := h.commitsWf c hc
    exact ⟨h.tokensLe, h.pendingLe, h.reqLePending, h.aneWaitLe, by dsimp only; omega, h.aneDoneLe,
      h.noMisorder, h.noInvalid, h.commitsWf, h.aneJobsWf, h.crossAcyclic⟩
  | aneFinish j hj hid _ =>
    obtain ⟨_, hle, _⟩ := h.aneJobsWf j hj
    exact ⟨h.tokensLe, h.pendingLe, h.reqLePending, h.aneWaitLe, h.gpuDoneLe, by dsimp only; omega,
      h.noMisorder, h.noInvalid, h.commitsWf, h.aneJobsWf, h.crossAcyclic⟩
  | hostWait _ _ _ _ => exact h
  | settle _ _ =>
    have hc := commitOpen_fine h false
    unfold afterSettle
    dsimp only
    exact ⟨hc.tokensLe, by dsimp only; omega, by dsimp only; omega, hc.aneWaitLe,
      by dsimp only; omega, hc.aneDoneLe, hc.noMisorder, hc.noInvalid, hc.commitsWf, hc.aneJobsWf, hc.crossAcyclic⟩

theorem fine {s : State} (r : Reach true true true s) : Fine s := by
  induction r with
  | start =>
    refine ⟨?_, by simp [start], by simp [start], by simp [start], by simp [start], by simp [start],
      rfl, rfl, ?_, ?_, ?_⟩
    · intro slot tok ht; simp [start] at ht
    · intro c hc; simp [start] at hc
    · intro j hj; simp [start] at hj
    · intro c hc; simp [start] at hc
  | step _ st ih => exact fine_step ih st

/-! ### Positive soundness theorems -/

/-- Every committed GPU command buffer waits strictly on earlier command buffers (`waitGpu < id`). -/
theorem dag_acyclic {s : State} (r : Reach true true true s) {c : CommitRec} (hc : c ∈ s.commits) :
    c.waitGpu < c.id :=
  ((fine r).commitsWf c hc).2.2.1

/-- Cross-engine GPU <-> ANE acyclicity: no GPU command buffer `c` and ANE job `j` can mutually wait
on one another (`j.id ≤ c.waitAne` and `c.id ≤ j.waitGpu` is unreachable). -/
theorem hetero_dag_acyclic {s : State} (r : Reach true true true s)
    {c : CommitRec} (hc : c ∈ s.commits) {j : AneJob} (hj : j ∈ s.aneJobs) :
    ¬ (j.id ≤ c.waitAne ∧ c.id ≤ j.waitGpu) :=
  (fine r).crossAcyclic c hc j hj

/-- No reachable state under `(true, true, true)` ever drops a waited token dependency. -/
theorem no_dropped_dep {s : State} (r : Reach true true true s) : ¬ DroppedDep s := by
  intro ⟨c, hc, hlt⟩
  have hge := ((fine r).commitsWf c hc).2.2.2.1
  omega

/-- No reachable state under `(true, true, true)` ever mis-orders an open CB on `WAIT_TOKEN`. -/
theorem no_misordered_open_cb {s : State} (r : Reach true true true s) : ¬ MisorderedOpenCb s := by
  intro hbad
  have hok := (fine r).noMisorder
  simp [MisorderedOpenCb, hok] at hbad

/-- No reachable state under `(true, true, true)` ever accepts an unrecorded event slot. -/
theorem no_invalid_slot {s : State} (r : Reach true true true s) : ¬ AcceptedInvalidSlot s := by
  intro hbad
  have hok := (fine r).noInvalid
  simp [AcceptedInvalidSlot, hok] at hbad

/-- Waiting on two recorded tokens in either order coalesces via `max`, so the consumer
command buffer waits for both producers before starting. -/
theorem multi_wait_join_sound (cur t1 t2 : Nat) :
    t1 ≤ applyWait true (applyWait true cur t1) t2 ∧
    t2 ≤ applyWait true (applyWait true cur t1) t2 ∧
    applyWait true (applyWait true cur t1) t2 = applyWait true (applyWait true cur t2) t1 := by
  simp only [applyWait, ↓reduceIte]
  omega

/-- Parameter-ring rollover after `WAIT_TOKEN` preserves happens-before transitively:
part 1 waits on `tok`, and part 2 waits on part 1 (`id > waitGpu >= tok`). -/
theorem rollover_transitive_wait {s : State} (h : Fine s) (ho : s.openCb = true)
    (tok : Nat) (hw : tok ≤ s.pendingWait) :
    let s2 := afterRollover s
    let s3 := commitOpen s2 false
    ∃ c1 c2, s3.commits = c2 :: c1 :: s.commits ∧ tok ≤ c1.waitGpu ∧ c1.id ≤ c2.waitGpu ∧ tok < c2.waitGpu := by
  intro s2 s3
  refine ⟨⟨s.seq + 1, if s.ordered then max s.pendingWait s.seq else s.pendingWait, s.aneWait, s.reqGpu⟩,
          ⟨s.seq + 2, max 0 (s.seq + 1), s.aneWait, 0⟩, ?_, ?_, ?_, ?_⟩
  · simp [s2, s3, afterRollover, commitOpen, ho]
  · cases s.ordered <;> simp <;> omega
  · simp
  · dsimp only; have := h.pendingLe; omega

/-- Fork-join concurrency witness: `CB1` (`id = 1`) feeds `CB2` (`id = 2`) and `CB3` (`id = 3`),
which both wait only on `1` (running concurrently without waiting on each other), and `CB4` (`id = 4`)
joins both branches (`waitGpu = 3`). -/
theorem fork_join_concurrent :
    ∃ s, Reach true true true s ∧
      s.commits = [⟨4, 3, 0, 3⟩, ⟨3, 1, 0, 1⟩, ⟨2, 1, 0, 1⟩, ⟨1, 0, 0, 0⟩] := by
  have r0 : Reach true true true start := .start
  have r1 := r0.step .encode
  have r2 := r1.step (.recordToken 0 false)
  have r3 := r2.step (.waitTokenValid 0 1 false (by decide))
  have r4 := r3.step .encode
  have r5 := r4.step (.recordToken 1 false)
  have r6 := r5.step (.waitTokenValid 0 1 false (by decide))
  have r7 := r6.step .encode
  have r8 := r7.step (.recordToken 2 false)
  have r9 := r8.step (.waitTokenValid 1 2 false (by decide))
  have r10 := r9.step (.waitTokenValid 2 3 false (by decide))
  have r11 := r10.step .encode
  have r12 := r11.step (.commit false rfl)
  exact ⟨_, r12, rfl⟩

/-- `HOST_WAIT_TOKEN` waits only up to the recorded token (`gpuDone = 1`) while a newer
command buffer (`seq = 2`) remains in flight on the GPU. -/
theorem host_wait_keeps_inflight :
    ∃ s, Reach true true true s ∧ s.gpuDone = 1 ∧ s.seq = 2 := by
  have r0 : Reach true true true start := .start
  have r1 := r0.step .encode
  have r2 := r1.step (.recordToken 0 false)
  have r3 := r2.step .encode
  have r4 := r3.step (.commit false rfl)
  have r5 := r4.step (.gpuFinish ⟨1, 0, 0, 0⟩ (by decide) rfl (by decide) (by decide))
  have r6 := r5.step (.hostWait 0 1 (by decide) (by decide))
  exact ⟨_, r6, rfl, rfl⟩

/-- `WAIT_ANE` with `BARRIER_POST = 0` enforces `waitAne = 1` on the consuming command buffer
without forcing `waitGpu = 1` behind an unrelated prior GPU command buffer. -/
theorem ane_wait_unordered_preserves_concurrency :
    ∃ s, Reach true true true s ∧
      s.commits = [⟨2, 0, 1, 0⟩, ⟨1, 0, 0, 0⟩] := by
  have r0 : Reach true true true start := .start
  have r1 := r0.step (.aneSubmit false)
  have r2 := r1.step .encode
  have r3 := r2.step (.waitAne 1 false (by decide) (by decide))
  have r4 := r3.step .encode
  have r5 := r4.step (.commit false rfl)
  exact ⟨_, r5, rfl⟩

/-! ### Negative counterexamples (direct negations of the soundness theorems above) -/

/-- Replacing `max(pendingWait, tok)` with plain assignment violates `no_dropped_dep`:
waiting on `slot 1` (tok = 2) then `slot 0` (tok = 1) produces `waitGpu = 1 < reqGpu = 2`. -/
theorem overwrite_wait_drops_earlier_branch :
    ∃ s, Reach false true true s ∧ DroppedDep s := by
  have r0 : Reach false true true start := .start
  have r1 := r0.step .encode
  have r2 := r1.step (.recordToken 0 false)
  have r3 := r2.step .encode
  have r4 := r3.step (.recordToken 1 false)
  have r5 := r4.step (.waitTokenValid 1 2 false (by decide))
  have r6 := r5.step (.waitTokenValid 0 1 false (by decide))
  have r7 := r6.step .encode
  have r8 := r7.step (.commit false rfl)
  exact ⟨_, r8, ⟨3, 1, 0, 2⟩, by decide, by decide⟩

/-- Skipping `fire_metal_commit` before `WAIT_TOKEN` violates `no_misordered_open_cb`:
an open command buffer encoded before `WAIT_TOKEN` gets attached to the new wait. -/
theorem skip_commit_on_wait_misorders_open_cb :
    ∃ s, Reach true false true s ∧ MisorderedOpenCb s := by
  have r0 : Reach true false true start := .start
  have r1 := r0.step .encode
  have r2 := r1.step (.recordToken 0 false)
  have r3 := r2.step .encode
  have r4 := r3.step (.waitTokenValid 0 1 false (by decide))
  exact ⟨_, r4, rfl⟩

/-- Allowing `WAIT_TOKEN` on an unrecorded slot (`event_valid[slot] == 0`) violates
`no_invalid_slot`, silently letting a consumer proceed without synchronizing. -/
theorem unchecked_unrecorded_slot_skips_sync :
    ∃ s, Reach true true false s ∧ AcceptedInvalidSlot s := by
  have r0 : Reach true true false start := .start
  have r1 := r0.step .encode
  have r2 := r1.step (.commit false rfl)
  have r3 := r2.step (.waitTokenInvalid 5 false rfl (by decide))
  exact ⟨_, r3, rfl⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``commitOpen_fine, ``fine_step, ``fine, ``dag_acyclic, ``hetero_dag_acyclic,
    ``no_dropped_dep, ``no_misordered_open_cb, ``no_invalid_slot,
    ``multi_wait_join_sound, ``rollover_transitive_wait,
    ``fork_join_concurrent, ``host_wait_keeps_inflight, ``ane_wait_unordered_preserves_concurrency,
    ``overwrite_wait_drops_earlier_branch, ``skip_commit_on_wait_misorders_open_cb,
    ``unchecked_unrecorded_slot_skips_sync]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.HeteroSync: audited {thms.length} theorems"

run_cmd auditAll

end Fire.HeteroSync
