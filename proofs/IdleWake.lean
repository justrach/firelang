import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.IdleWake

universe u
variable {α : Type u}

/-! The wait and wake of `runtime/heap.c` on Linux: no waiter sleeps through a change.

    wait(old): count += 1; loop { t = turn; if (word != old) break; FUTEX_WAIT(turn, t) }; count -= 1
    wake():    (the caller changed the word)  if (count) { turn += 1; FUTEX_WAKE(turn, all) }

Every access is SEQ_CST, so a run is some interleaving of the steps below, for any number of waiters
and wakers. FUTEX_WAIT compares and falls asleep in one step, as the kernel promises. The count is
modelled by what it stands for: it is zero exactly if no waiter is between its two changes of it.
The turn has 32 bits in the runtime and none too few here: a waiter would have to miss 2^32 wakes.

`turnFirst` and `fresh` are true for the runtime. Without either there is a run that ends with a
waiter asleep on a word that changed, and nobody left to wake it. -/

inductive Waiter
  | out                 -- not registered in the count
  | loop                -- registered, about to load the turn
  | turn (t : Nat)      -- loaded the turn, about to load the word
  | same                -- wrong order: loaded the word, which had the old value, before the turn
  | checked (t : Nat)   -- loaded both, about to call FUTEX_WAIT
  | asleep

inductive Waker
  | idle
  | changed             -- changed the word, about to load the count
  | sleepers            -- the count was not zero, about to add to the turn
  | turned              -- about to call FUTEX_WAKE

structure State where
  word : Nat
  turn : Nat
  old : Nat → Nat       -- the value each waiter waits to see changed
  waiter : Nat → Waiter
  waker : Nat → Waker

def set (f : Nat → α) (i : Nat) (v : α) : Nat → α := fun j => if j = i then v else f j

inductive Step (turnFirst fresh : Bool) (s : State) : State → Prop
  | enter (i o) : s.waiter i = .out → Step turnFirst fresh s { s with waiter := set s.waiter i .loop, old := set s.old i o }
  | loadTurn (i) : turnFirst = true → s.waiter i = .loop → Step turnFirst fresh s { s with waiter := set s.waiter i (.turn s.turn) }
  | keep (i t) : s.waiter i = .turn t → s.word = s.old i → Step turnFirst fresh s { s with waiter := set s.waiter i (.checked t) }
  | leave (i t) : s.waiter i = .turn t → s.word ≠ s.old i → Step turnFirst fresh s { s with waiter := set s.waiter i .out }
  | wordFirst (i) : turnFirst = false → s.waiter i = .loop → s.word = s.old i → Step turnFirst fresh s { s with waiter := set s.waiter i .same }
  | turnLast (i) : s.waiter i = .same → Step turnFirst fresh s { s with waiter := set s.waiter i (.checked s.turn) }
  | sleep (i) : s.waiter i = .checked s.turn → Step turnFirst fresh s { s with waiter := set s.waiter i .asleep }
  | again (i t) : s.waiter i = .checked t → t ≠ s.turn → Step turnFirst fresh s { s with waiter := set s.waiter i .loop }
  | change (k v) : s.waker k = .idle → Step turnFirst fresh s { s with word := v, waker := set s.waker k .changed }
  | nobody (k) : s.waker k = .changed → (∀ i, s.waiter i = .out) → Step turnFirst fresh s { s with waker := set s.waker k .idle }
  | somebody (k i) : s.waker k = .changed → s.waiter i ≠ .out → Step turnFirst fresh s { s with waker := set s.waker k .sleepers }
  | newTurn (k) : s.waker k = .sleepers →
      Step turnFirst fresh s { s with turn := if fresh then s.turn + 1 else s.turn, waker := set s.waker k .turned }
  | wake (k) : s.waker k = .turned →
      Step turnFirst fresh s { s with waiter := fun i => match s.waiter i with | .asleep => .loop | w => w, waker := set s.waker k .idle }

inductive Reach (turnFirst fresh : Bool) : State → Prop
  | start (word turn old) : Reach turnFirst fresh ⟨word, turn, old, fun _ => .out, fun _ => .idle⟩
  | step {s s'} : Reach turnFirst fresh s → Step turnFirst fresh s s' → Reach turnFirst fresh s'

/-- What holds for waiter `i` after every step: the turn it loaded is not from the future, and if the
word changed since it looked, then either a new turn keeps it from falling asleep or a waker is on
its way that will see to it. -/
def Fine (s : State) (i : Nat) : Prop :=
  match s.waiter i with
  | .turn t => t ≤ s.turn
  | .same => False
  | .checked t => t ≤ s.turn ∧ (s.word ≠ s.old i → t < s.turn ∨ ∃ k, s.waker k = .changed ∨ s.waker k = .sleepers)
  | .asleep => s.word ≠ s.old i → ∃ k, s.waker k ≠ .idle
  | _ => True

variable {s s' : State}

/-- A step of waiter `i` alone keeps what holds for the others. -/
theorem fine_other {s : State} {i j : Nat} {w : Waiter} {o : Nat → Nat} (ne : j ≠ i) (same : o j = s.old j)
    (h : Fine s j) : Fine { s with waiter := set s.waiter i w, old := o } j := by
  simpa [Fine, set, ne, same] using h

/-- A waker that moves from one step on its way to the next is still under way. -/
theorem still {f : Nat → Waker} {k k' : Nat} {w : Waker} (P : Waker → Prop) (new : P w) (old : P (f k')) :
    ∃ k', P (set f k w k') := by
  by_cases e : k' = k
  · exact ⟨k, by simpa [set] using new⟩
  · exact ⟨k', by simpa [set, e] using old⟩

theorem fine_step (h : ∀ i, Fine s i) (st : Step true true s s') : ∀ i, Fine s' i := by
  intro j
  have hj := h j
  cases st with
  | enter i o _ =>
    by_cases e : j = i
    · subst e; simp [Fine, set]
    · exact fine_other e (by simp [set, e]) hj
  | loadTurn i _ _ =>
    by_cases e : j = i
    · subst e; simp [Fine, set]
    · exact fine_other e rfl hj
  | keep i t at_ eq =>
    by_cases e : j = i
    · subst e; simp only [Fine, at_] at hj; simp [Fine, set, eq, hj]
    · exact fine_other e rfl hj
  | leave i t _ _ =>
    by_cases e : j = i
    · subst e; simp [Fine, set]
    · exact fine_other e rfl hj
  | wordFirst i no _ _ => cases no
  | turnLast i at_ => have hi := h i; simp [Fine, at_] at hi
  | sleep i at_ =>
    by_cases e : j = i
    · subst e
      simp only [Fine, at_] at hj
      simp only [Fine, set, ite_true]
      intro ne
      rcases hj.2 ne with lt | ⟨k, w | w⟩
      · exact absurd lt (Nat.lt_irrefl _)
      · exact ⟨k, by simp [w]⟩
      · exact ⟨k, by simp [w]⟩
    · exact fine_other e rfl hj
  | again i t _ _ =>
    by_cases e : j = i
    · subst e; simp [Fine, set]
    · exact fine_other e rfl hj
  | change k v _ =>
    have on : ∃ k', set s.waker k .changed k' = .changed := ⟨k, by simp [set]⟩
    obtain ⟨k', on⟩ := on
    simp only [Fine] at hj ⊢
    split <;> simp_all
    · exact fun _ => .inr ⟨k', .inl on⟩
    · exact fun _ => ⟨k', by simp [on]⟩
  | nobody k _ none => simp [Fine, none j]
  | somebody k i at_ _ =>
    simp only [Fine] at hj ⊢
    split <;> simp_all
    · intro ne
      rcases hj.2 ne with lt | ⟨k', w⟩
      · exact .inl lt
      · exact .inr (still (fun w => w = .changed ∨ w = .sleepers) (.inr rfl) w)
    · intro ne
      obtain ⟨k', w⟩ := hj ne
      exact still (· ≠ .idle) (by simp) w
  | newTurn k at_ =>
    simp only [Fine] at hj ⊢
    split <;> simp_all
    · omega
    · exact ⟨by omega, fun _ => .inl (by omega)⟩
    · intro ne
      obtain ⟨k', w⟩ := hj ne
      exact still (· ≠ .idle) (by simp) w
  | wake k at_ =>
    simp only [Fine] at hj ⊢
    cases w : s.waiter j <;> simp_all
    intro ne
    rcases hj.2 ne with lt | ⟨k', w'⟩
    · exact .inl lt
    · refine .inr ⟨k', ?_⟩
      have : k' ≠ k := by intro e; subst e; simp [at_] at w'
      simpa [set, this] using w'

/-- When no waker is under way, no waiter sleeps on a word that has changed. -/
theorem no_lost_wake (r : Reach true true s) (quiet : ∀ k, s.waker k = .idle) (i : Nat)
    (sleeps : s.waiter i = .asleep) : s.word = s.old i := by
  have fine : ∀ i, Fine s i := by
    clear quiet sleeps
    induction r with
    | start => intro i; simp [Fine]
    | step _ st ih => exact fine_step ih st
  have h := fine i
  simp only [Fine, sleeps] at h
  exact Decidable.byContradiction fun ne => (h ne).elim fun k w => w (quiet k)

def Lost (s : State) : Prop := (∀ k, s.waker k = .idle) ∧ ∃ i, s.waiter i = .asleep ∧ s.word ≠ s.old i

theorem none_lost (r : Reach true true s) : ¬ Lost s :=
  fun ⟨quiet, i, sleeps, ne⟩ => ne (no_lost_wake r quiet i sleeps)

/-- The turn loaded after the word: change, new turn and wake all fit between the two loads. -/
theorem wrong_order_loses : ∃ s, Reach false true s ∧ Lost s := by
  have r := Reach.start (turnFirst := false) (fresh := true) 0 0 fun _ => 0
  have r := r.step (.enter 0 0 rfl)
  have r := r.step (.wordFirst 0 rfl rfl rfl)
  have r := r.step (.change 0 1 rfl)
  have r := r.step (.somebody 0 0 rfl (by simp [set]))
  have r := r.step (.newTurn 0 rfl)
  have r := r.step (.wake 0 rfl)
  have r := r.step (.turnLast 0 rfl)
  have r := r.step (.sleep 0 rfl)
  exact ⟨_, r, by intro k; by_cases e : k = 0 <;> simp [set, e], 0, by simp [set], by simp [set]⟩

/-- No new turn before the wake: all of it fits between the last load and FUTEX_WAIT. -/
theorem same_turn_loses : ∃ s, Reach true false s ∧ Lost s := by
  have r := Reach.start (turnFirst := true) (fresh := false) 0 0 fun _ => 0
  have r := r.step (.enter 0 0 rfl)
  have r := r.step (.loadTurn 0 rfl rfl)
  have r := r.step (.keep 0 0 rfl rfl)
  have r := r.step (.change 0 1 rfl)
  have r := r.step (.somebody 0 0 rfl (by simp [set]))
  have r := r.step (.newTurn 0 rfl)
  have r := r.step (.wake 0 rfl)
  have r := r.step (.sleep 0 rfl)
  exact ⟨_, r, by intro k; by_cases e : k = 0 <;> simp [set, e], 0, by simp [set], by simp [set]⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``fine_other, ``still, ``fine_step, ``no_lost_wake, ``none_lost, ``wrong_order_loses, ``same_turn_loses]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.IdleWake: audited {thms.length} theorems"

run_cmd auditAll

end Fire.IdleWake
