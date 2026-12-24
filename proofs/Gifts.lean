import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.Gifts

universe u
variable {α : Type u}

/-! How the workers of `examples/tools/pure/ffd.fire` pass directories on and find out that all is done.

Each worker has a box. In it is its gift, which any worker may take, and a word by which it is called:
`look` when there is a gift, `over` when all is done. `count` (hBusy) counts the workers that have
something to do and the gifts. The one that brings it to zero tells everybody that all is done.

    give:       count += 1; gift = 1; pick a worker that says it is idle: word = look
    nextStack:  if (gift of k) { gift of k = 0; if (busy) count -= 1; return }
                if (word == look) word = none;  say "idle";  if (busy && --count == 0) all words = over
                look at the gifts once more, or wait until (word != none);  if (word != over) start again

Every access is SEQ_CST, so a run is some interleaving of the steps below, for any number of workers.
That a worker which waits for its word sees it change is `IdleWake.lean`.

`countFirst` and `keep` are true for the tool. A gift that can be taken before it is counted, or a word
that is cleared whatever it says, each have a run in which a worker goes home too early or never. -/

inductive Worker
  | busy                -- has directories to read, or has just found that it has none left
  | counted             -- counted its gift, about to lay it out
  | laid                -- wrong order: laid its gift out, about to count it
  | two                 -- took a gift while busy: about to take one from the count
  | idle                -- counts no more
  | last                -- brought the count to zero, about to tell everybody

inductive Word
  | none | look | over

structure State where
  count : Nat
  worker : Nat → Worker
  gift : Nat → Bool
  word : Nat → Word

def set (f : Nat → α) (i : Nat) (v : α) : Nat → α := fun j => if j = i then v else f j

variable (n : Nat) (countFirst keep : Bool)

inductive Step (s : State) : State → Prop
  | count (i) : i < n → countFirst = true → s.worker i = .busy → s.gift i = false →
      Step s { s with count := s.count + 1, worker := set s.worker i .counted }
  | lay (i) : i < n → s.worker i = .counted → Step s { s with gift := set s.gift i true, worker := set s.worker i .busy }
  | layFirst (i) : i < n → countFirst = false → s.worker i = .busy → s.gift i = false →
      Step s { s with gift := set s.gift i true, worker := set s.worker i .laid }
  | countLast (i) : i < n → s.worker i = .laid → Step s { s with count := s.count + 1, worker := set s.worker i .busy }
  | call (i k) : i < n → k < n → s.worker i = .busy → Step s { s with word := set s.word k .look }
  | takeBusy (i k) : i < n → k < n → s.worker i = .busy → s.gift k = true →
      Step s { s with gift := set s.gift k false, worker := set s.worker i .two }
  | one (i) : i < n → s.worker i = .two → Step s { s with count := s.count - 1, worker := set s.worker i .busy }
  | takeIdle (i k) : i < n → k < n → s.worker i = .idle → s.gift k = true →
      Step s { s with gift := set s.gift k false, worker := set s.worker i .busy }
  | rest (i) : i < n → s.worker i = .busy → s.count ≠ 1 → Step s { s with count := s.count - 1, worker := set s.worker i .idle }
  | restLast (i) : i < n → s.worker i = .busy → s.count = 1 → Step s { s with count := 0, worker := set s.worker i .last }
  | tell (i) : i < n → s.worker i = .last → Step s { s with word := fun _ => .over, worker := set s.worker i .idle }
  | clear (i) : i < n → s.worker i = .idle → s.word i = .look ∨ keep = false → Step s { s with word := set s.word i .none }

/-- Worker 0 begins with everything there is to do. -/
inductive Reach : State → Prop
  | start : Reach ⟨1, fun i => if i = 0 then .busy else .idle, fun _ => false, fun _ => .none⟩
  | step {s s'} : Reach s → Step n countFirst keep s s' → Reach s'

/-- What is to be counted for a worker, and for a gift. -/
def tokens : Worker → Nat
  | .busy | .laid => 1
  | .counted | .two => 2
  | .idle | .last => 0

def one : Bool → Nat
  | true => 1
  | false => 0

def sum (g : α → Nat) (f : Nat → α) : Nat → Nat
  | 0 => 0
  | i + 1 => sum g f i + g (f i)

theorem sum_same (g : α → Nat) {f f' : Nat → α} {n : Nat} (h : ∀ j, j < n → f j = f' j) : sum g f n = sum g f' n := by
  induction n with
  | zero => rfl
  | succ n ih => simp only [sum, ih fun j lt => h j (by omega), h n (by omega)]

theorem sum_set (g : α → Nat) (f : Nat → α) {i n : Nat} (v : α) (lt : i < n) :
    sum g (set f i v) n + g (f i) = sum g f n + g v := by
  induction n with
  | zero => omega
  | succ n ih =>
    by_cases e : i = n
    · subst e
      have : sum g (set f i v) i = sum g f i := sum_same g fun j lt => by simp [set, Nat.ne_of_lt lt]
      simp only [sum, this, set, ite_true]; omega
    · have := ih (by omega)
      have ne : n ≠ i := fun h => e h.symm
      simp only [sum, set, ne, ite_false] at this ⊢; omega

theorem le_sum (g : α → Nat) (f : Nat → α) {i n : Nat} (lt : i < n) : g (f i) ≤ sum g f n := by
  induction n with
  | zero => omega
  | succ n ih =>
    by_cases e : i = n
    · subst e; simp only [sum]; omega
    · have := ih (by omega); simp only [sum]; omega

/-- A worker lays out its next gift when the last one is gone, and never before it has counted it. -/
def Free (w : Worker) (gift : Bool) : Prop :=
  match w with
  | .counted => gift = false
  | .laid => False
  | _ => True

def Told (s : State) : Prop := ∀ i, i < n → s.word i = .over

/-- The count is right, and it is zero from when one worker is about to tell the others. -/
structure Fine (s : State) : Prop where
  counts : s.count = sum tokens s.worker n + sum one s.gift n
  early : ∀ i, i < n → s.worker i = .last ∨ s.word i = .over → s.count = 0
  late : s.count = 0 → (∃ i, i < n ∧ s.worker i = .last) ∨ Told n s
  free : ∀ i, Free (s.worker i) (s.gift i)

variable {s s' : State}

/-- While something is counted, nobody tells and nobody was told. -/
theorem Fine.quiet (h : Fine n s) (some : s.count ≠ 0) (i : Nat) (lt : i < n) : s.worker i ≠ .last ∧ s.word i ≠ .over :=
  ⟨fun e => some (h.early i lt (.inl e)), fun e => some (h.early i lt (.inr e))⟩

theorem fine_of_quiet (counts : s.count = sum tokens s.worker n + sum one s.gift n) (some : s.count ≠ 0)
    (q : ∀ i, i < n → s.worker i ≠ .last ∧ s.word i ≠ .over) (free : ∀ i, Free (s.worker i) (s.gift i)) : Fine n s :=
  ⟨counts, fun i lt e => (e.elim (q i lt).1 (q i lt).2).elim, fun e => (some e).elim, free⟩

theorem free_set {f : Nat → Worker} {g : Nat → Bool} (h : ∀ i, Free (f i) (g i)) (i : Nat) {v : Worker}
    (new : Free v (g i)) : ∀ j, Free (set f i v j) (g j) := by
  intro j; by_cases e : j = i
  · subst e; simpa [set] using new
  · simpa [set, e] using h j

theorem free_take {f : Nat → Worker} {g : Nat → Bool} (h : ∀ i, Free (f i) (g i)) (k : Nat) :
    ∀ j, Free (f j) (set g k false j) := by
  intro j; have hj := h j
  by_cases e : j = k
  · subst e; revert hj; cases f j <;> simp [Free, set]
  · simpa [set, e] using hj

theorem quiet_set {f : Nat → Worker} {w : Nat → Word} (q : ∀ i, i < n → f i ≠ .last ∧ w i ≠ .over) (i : Nat) {v : Worker}
    (ne : v ≠ .last) : ∀ j, j < n → set f i v j ≠ .last ∧ w j ≠ .over := by
  intro j lt; by_cases e : j = i
  · subst e; simpa [set] using ⟨ne, (q j lt).2⟩
  · simpa [set, e] using q j lt

theorem fine_step (h : Fine n s) (st : Step n true true s s') : Fine n s' := by
  have c := h.counts
  cases st with
  | count i lt _ at_ none =>
    have t := le_sum tokens s.worker lt; have a := sum_set tokens s.worker .counted lt
    simp only [at_, tokens] at t a
    exact fine_of_quiet n (by simp only; omega) (by simp) (quiet_set n (h.quiet n (by omega)) i (by simp))
      (free_set h.free i none)
  | lay i lt at_ =>
    have t := le_sum tokens s.worker lt; have a := sum_set tokens s.worker .busy lt
    have b := sum_set one s.gift true lt; have free := h.free i
    simp only [at_, tokens, Free] at t a free
    simp only [free, one] at b
    refine fine_of_quiet n (by simp only; omega) (by simp only; omega) (quiet_set n (h.quiet n (by omega)) i (by simp)) fun j => ?_
    by_cases e : j = i
    · subst e; simp [set, Free]
    · simpa [set, e] using h.free j
  | layFirst i _ no => cases no
  | countLast i lt at_ => have free := h.free i; simp [at_, Free] at free
  | call i k lt _ at_ =>
    have t := le_sum tokens s.worker lt
    simp only [at_, tokens] at t
    have q := h.quiet n (by omega)
    refine fine_of_quiet n c (by simp only; omega) (fun j lj => ⟨(q j lj).1, ?_⟩) h.free
    by_cases e : j = k
    · subst e; simp [set]
    · simpa [set, e] using (q j lj).2
  | takeBusy i k lt lk at_ full =>
    have t := le_sum tokens s.worker lt; have a := sum_set tokens s.worker .two lt
    have b := sum_set one s.gift false lk
    simp only [at_, tokens, full, one] at t a b
    exact fine_of_quiet n (by simp only; omega) (by simp only; omega) (quiet_set n (h.quiet n (by omega)) i (by simp))
      (free_set (free_take h.free k) i trivial)
  | one i lt at_ =>
    have t := le_sum tokens s.worker lt; have a := sum_set tokens s.worker .busy lt
    simp only [at_, tokens] at t a
    exact fine_of_quiet n (by simp only; omega) (by simp only; omega) (quiet_set n (h.quiet n (by omega)) i (by simp))
      (free_set h.free i trivial)
  | takeIdle i k lt lk at_ full =>
    have t := le_sum one s.gift lk; have a := sum_set tokens s.worker .busy lt
    have b := sum_set one s.gift false lk
    simp only [at_, tokens, full, one] at t a b
    exact fine_of_quiet n (by simp only; omega) (by simp only; omega) (quiet_set n (h.quiet n (by omega)) i (by simp))
      (free_set (free_take h.free k) i trivial)
  | rest i lt at_ more =>
    have t := le_sum tokens s.worker lt; have a := sum_set tokens s.worker .idle lt
    simp only [at_, tokens] at t a
    exact fine_of_quiet n (by simp only; omega) (by simp only; omega) (quiet_set n (h.quiet n (by omega)) i (by simp))
      (free_set h.free i trivial)
  | restLast i lt at_ last =>
    have t := le_sum tokens s.worker lt; have a := sum_set tokens s.worker .last lt
    simp only [at_, tokens] at t a
    exact ⟨by simp only; omega, fun _ _ _ => rfl, fun _ => .inl ⟨i, lt, by simp [set]⟩, free_set h.free i trivial⟩
  | tell i lt at_ =>
    have zero := h.early i lt (.inl at_)
    have a := sum_set tokens s.worker .idle lt
    simp only [at_, tokens] at a
    exact ⟨by simp only; omega, fun _ _ _ => zero, fun _ => .inr fun _ _ => rfl, free_set h.free i trivial⟩
  | clear i lt at_ look =>
    have look : s.word i = .look := look.resolve_right (by simp)
    refine ⟨c, fun j lj e => h.early j lj (e.imp_right fun w => ?_), fun zero => (h.late zero).imp_right fun told => ?_, h.free⟩
    · by_cases e : j = i
      · subst e; simp [set] at w
      · simpa [set, e] using w
    · have := told i lt; simp [look] at this

theorem fine (some : 0 < n) (r : Reach n true true s) : Fine n s := by
  induction r with
  | start =>
    have a : ∀ m, sum tokens (fun i => if i = 0 then Worker.busy else .idle) (m + 1) = 1 := by
      intro m; induction m with
      | zero => rfl
      | succ m ih => rw [sum, ih]; simp [tokens]
    have b : ∀ m, sum one (fun _ => false) m = 0 := by
      intro m; induction m with
      | zero => rfl
      | succ m ih => simp [sum, ih, one]
    obtain ⟨m, rfl⟩ := Nat.exists_eq_succ_of_ne_zero (Nat.ne_of_gt some)
    refine fine_of_quiet _ (by simp [a, b]) (by simp) (fun i _ => ?_) fun i => ?_
    · by_cases e : i = 0 <;> simp [e]
    · by_cases e : i = 0 <;> simp [e, Free]
  | step _ st ih => exact fine_step n ih st

/-- Whoever is told that all is done, or tells it, is right: no worker has anything to do, and there is no gift. -/
theorem none_too_early (some : 0 < n) (r : Reach n true true s) {i : Nat} (lt : i < n)
    (told : s.worker i = .last ∨ s.word i = .over) (k : Nat) (lk : k < n) :
    (s.worker k = .idle ∨ s.worker k = .last) ∧ s.gift k = false := by
  have h := fine n some r
  have zero := h.early i lt told
  have c := h.counts
  have t := le_sum tokens s.worker lk; have g := le_sum one s.gift lk
  constructor
  · cases w : s.worker k <;> simp_all [tokens]
  · cases w : s.gift k <;> simp_all [one]

/-- When no worker has anything to do and there is no gift, one is about to tell everybody, or everybody is told. -/
theorem none_forgotten (some : 0 < n) (r : Reach n true true s)
    (done : ∀ i, i < n → s.worker i = .idle ∧ s.gift i = false) : Told n s := by
  have h := fine n some r
  have a : sum tokens s.worker n = sum tokens (fun _ => .idle) n := sum_same tokens fun i lt => (done i lt).1
  have b : sum one s.gift n = sum one (fun _ => false) n := sum_same one fun i lt => (done i lt).2
  have za : ∀ m, sum tokens (fun _ => Worker.idle) m = 0 := by
    intro m; induction m with
    | zero => rfl
    | succ m ih => simp [sum, ih, tokens]
  have zb : ∀ m, sum one (fun _ => false) m = 0 := by
    intro m; induction m with
    | zero => rfl
    | succ m ih => simp [sum, ih, one]
  rcases h.late (by rw [h.counts, a, b, za, zb]) with ⟨i, lt, at_⟩ | told
  · simp [done i lt] at at_
  · exact told

/-- A gift that is laid out before it is counted: worker 1 takes it, is done with it and tells everybody that all
is done, while worker 0 still has directories to read. -/
theorem counted_late_ends_early : ∃ s, Reach 2 false true s ∧ s.word 0 = .over ∧ s.worker 0 = .laid := by
  have r := Reach.start (n := 2) (countFirst := false) (keep := true)
  have r := r.step (.layFirst 0 (by omega) rfl rfl rfl)
  have r := r.step (.takeIdle 1 0 (by omega) (by omega) rfl rfl)
  have r := r.step (.restLast 1 (by omega) rfl rfl)
  have r := r.step (.tell 1 (by omega) rfl)
  exact ⟨_, r, rfl, rfl⟩

/-- A word that is cleared whatever it says: worker 0 was told, and then waits forever. -/
theorem cleared_blindly_waits : ∃ s, Reach 1 true false s ∧ s.count = 0 ∧ s.worker 0 = .idle ∧ s.word 0 = .none := by
  have r := Reach.start (n := 1) (countFirst := true) (keep := false)
  have r := r.step (.restLast 0 (by omega) rfl rfl)
  have r := r.step (.tell 0 (by omega) rfl)
  have r := r.step (.clear 0 (by omega) rfl (.inr rfl))
  exact ⟨_, r, rfl, rfl, rfl⟩

/-! How the program ends. `left` (hLeft) counts the workers that have not ended (`worker`, `ending`):

    write my lines, or leave them for the last one;  note it if that failed;  if (--left == 0) { write the rest; exit }

So whoever ends the program is alone: all the others have written, and will only give back their memory.
The exit code is that of all of them, whatever their order. `writeFirst` is true for the tool. -/

inductive Phase
  | works                -- has directories to read, or lines to write
  | wrote                -- has written its lines and noted whether that failed
  | gone                 -- took one from the count, and was not the last
  | owes                 -- wrong order: took one from the count, and still has lines to write
  | last                 -- brought the count to zero, about to end the program

structure Run where
  left : Nat
  phase : Nat → Phase
  fault : Nat → Bool     -- whether the lines of this worker could not be written
  failed : Bool          -- hFailed

inductive Ends (writeFirst : Bool) (r : Run) : Run → Prop
  | write (i) (bad) : i < n → r.phase i = .works → Ends writeFirst r
      { r with phase := set r.phase i .wrote, fault := set r.fault i bad, failed := r.failed || bad }
  | leave (i) : i < n → r.phase i = .wrote → r.left ≠ 1 → Ends writeFirst r { r with left := r.left - 1, phase := set r.phase i .gone }
  | leaveLast (i) : i < n → r.phase i = .wrote → r.left = 1 → Ends writeFirst r { r with left := 0, phase := set r.phase i .last }
  | leaveFirst (i) : i < n → writeFirst = false → r.phase i = .works → r.left ≠ 1 →
      Ends writeFirst r { r with left := r.left - 1, phase := set r.phase i .owes }

inductive Runs (writeFirst : Bool) : Run → Prop
  | start : Runs writeFirst ⟨n, fun _ => .works, fun _ => false, false⟩
  | step {r r'} : Runs writeFirst r → Ends n writeFirst r r' → Runs writeFirst r'

def stays : Phase → Nat
  | .works | .wrote => 1
  | .gone | .owes | .last => 0

structure Sound (r : Run) : Prop where
  counts : r.left = sum stays r.phase n
  inOrder : ∀ i, r.phase i ≠ .owes
  zero : 0 < n → r.left = 0 → ∃ i, i < n ∧ r.phase i = .last
  alone : ∀ i, i < n → r.phase i = .last → r.left = 0 ∧ ∀ k, k < n → r.phase k = .last → k = i
  told : r.failed = true ↔ ∃ i, i < n ∧ r.fault i = true
  clean : ∀ i, r.phase i = .works → r.fault i = false

variable {r r' : Run}

theorem sound_step (h : Sound n r) (st : Ends n true r r') : Sound n r' := by
  have c := h.counts
  cases st with
  | write i bad lt at_ =>
    have t := le_sum stays r.phase lt; have a := sum_set stays r.phase .wrote lt
    simp only [at_, stays] at t a
    have some : ∀ k, k < n → r.phase k ≠ .last := fun k lk e => by have := (h.alone k lk e).1; omega
    refine ⟨by simp only; omega, fun k => ?_, fun _ z => by simp only at z; omega, fun k lk e => ?_, ?_, fun k e => ?_⟩
    · by_cases e : k = i
      · subst e; simp [set]
      · simpa [set, e] using h.inOrder k
    · by_cases ne : k = i
      · subst ne; simp [set] at e
      · simp only [set, ne, ite_false] at e; exact (some k lk e).elim
    · constructor
      · intro f
        rcases Bool.or_eq_true _ _ ▸ f with f | f
        · obtain ⟨k, lk, e⟩ := h.told.1 f
          refine ⟨k, lk, ?_⟩
          have ne : k ≠ i := fun ne => by subst ne; simp [h.clean k at_] at e
          simpa [set, ne] using e
        · exact ⟨i, lt, by simpa [set] using f⟩
      · rintro ⟨k, lk, e⟩
        by_cases ne : k = i
        · subst ne; simp only [set, ite_true] at e; simp [e]
        · simp only [set, ne, ite_false] at e; simp [h.told.2 ⟨k, lk, e⟩]
    · by_cases ne : k = i
      · subst ne; simp [set] at e
      · simp only [set, ne, ite_false] at e ⊢; exact h.clean k e
  | leave i lt at_ more =>
    have t := le_sum stays r.phase lt; have a := sum_set stays r.phase .gone lt
    simp only [at_, stays] at t a
    have some : ∀ k, k < n → r.phase k ≠ .last := fun k lk e => by have := (h.alone k lk e).1; omega
    refine ⟨by simp only; omega, fun k => ?_, fun _ z => by simp only at z; omega, fun k lk e => ?_, h.told, fun k e => ?_⟩
    · by_cases e : k = i
      · subst e; simp [set]
      · simpa [set, e] using h.inOrder k
    · by_cases ne : k = i
      · subst ne; simp [set] at e
      · simp only [set, ne, ite_false] at e; exact (some k lk e).elim
    · by_cases ne : k = i
      · subst ne; simp [set] at e
      · simp only [set, ne, ite_false] at e; exact h.clean k e
  | leaveLast i lt at_ one =>
    have a := sum_set stays r.phase .last lt
    simp only [at_, stays] at a
    have some : ∀ k, k < n → r.phase k ≠ .last := fun k lk e => by have := (h.alone k lk e).1; omega
    have only : ∀ k, k < n → set r.phase i .last k = .last → k = i := fun k lk e => by
      by_cases ne : k = i
      · exact ne
      · simp only [set, ne, ite_false] at e; exact (some k lk e).elim
    refine ⟨by simp only; omega, fun k => ?_, fun _ _ => ⟨i, lt, by simp [set]⟩, fun k lk e => ⟨rfl, fun j lj f => ?_⟩, h.told, fun k e => ?_⟩
    · by_cases e : k = i
      · subst e; simp [set]
      · simpa [set, e] using h.inOrder k
    · rw [only j lj f, only k lk e]
    · by_cases ne : k = i
      · subst ne; simp [set] at e
      · simp only [set, ne, ite_false] at e; exact h.clean k e
  | leaveFirst i _ no => cases no

theorem sound (runs : Runs n true r) : Sound n r := by
  induction runs with
  | start =>
    have a : ∀ m, sum stays (fun _ => Phase.works) m = m := by
      intro m; induction m with
      | zero => rfl
      | succ m ih => simp [sum, ih, stays]
    exact ⟨(a n).symm, by simp, fun some z => by simp only at z; omega, by simp, by simp, by simp⟩
  | step _ st ih => exact sound_step n ih st

/-- Whoever ends the program is the only one to do so, all the others have written their lines and are gone, and it
knows whether any of them could not. -/
theorem ends_alone (runs : Runs n true r) {i : Nat} (lt : i < n) (at_ : r.phase i = .last) :
    (∀ k, k < n → k ≠ i → r.phase k = .gone) ∧ (r.failed = true ↔ ∃ k, k < n ∧ r.fault k = true) := by
  have h := sound n runs
  refine ⟨fun k lk ne => ?_, h.told⟩
  have t := le_sum stays r.phase lk
  have c := h.counts; have z := (h.alone i lt at_).1
  cases w : r.phase k with
  | gone => rfl
  | owes => exact (h.inOrder k w).elim
  | last => exact (ne ((h.alone i lt at_).2 k lk w)).elim
  | works | wrote => simp only [w, stays] at t; omega

/-- When all workers are through, one of them ends the program. -/
theorem somebody_ends (some : 0 < n) (runs : Runs n true r) (all : ∀ i, i < n → r.phase i = .gone ∨ r.phase i = .last) :
    ∃ i, i < n ∧ r.phase i = .last := by
  have h := sound n runs
  have a : sum stays r.phase n = sum stays (fun _ => .gone) n :=
    Nat.le_antisymm (by
      have : ∀ m, m ≤ n → sum stays r.phase m ≤ sum stays (fun _ => Phase.gone) m := by
        intro m; induction m with
        | zero => intro _; exact Nat.le_refl _
        | succ m ih => intro le; have := ih (by omega); rcases all m (by omega) with e | e <;> simp only [sum, e, stays] <;> omega
      exact this n (Nat.le_refl n)) (by
      have : ∀ m, sum stays (fun _ => Phase.gone) m = 0 := by
        intro m; induction m with
        | zero => rfl
        | succ m ih => simp [sum, ih, stays]
      rw [this]; omega)
  have b : ∀ m, sum stays (fun _ => Phase.gone) m = 0 := by
    intro m; induction m with
    | zero => rfl
    | succ m ih => simp [sum, ih, stays]
  exact h.zero some (by rw [h.counts, a, b])

/-- A worker that takes one from the count before it writes: worker 1 ends the program while worker 0 still has lines. -/
theorem counted_before_written_loses : ∃ s, Runs 2 false s ∧ s.phase 1 = .last ∧ s.phase 0 = .owes := by
  have r := Runs.start (n := 2) (writeFirst := false)
  have r := r.step (.leaveFirst 0 (by omega) rfl rfl (by simp))
  have r := r.step (.write 1 false (by omega) rfl)
  have r := r.step (.leaveLast 1 (by omega) rfl rfl)
  exact ⟨_, r, rfl, rfl⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``sum_set, ``le_sum, ``Fine.quiet, ``fine_of_quiet, ``fine_step, ``fine, ``none_too_early, ``none_forgotten,
    ``counted_late_ends_early, ``cleared_blindly_waits, ``sound_step, ``sound, ``ends_alone, ``somebody_ends,
    ``counted_before_written_loses]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.Gifts: audited {thms.length} theorems"

run_cmd auditAll

end Fire.Gifts
