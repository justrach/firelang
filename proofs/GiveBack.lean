import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

/-
Buffers that a function hands back (`bootstrap/give.fire`).

A call moves its buffers into the function. Each way out of the function puts the buffers that come back into words of a
block in the frame of the caller, and the caller takes them from there right behind the call. All calls in a function
share one block, and nothing clears it, so an old value may still be there. A buffer is freed by the name that has it at
the end of its scope. If two names have the same one, it is freed twice; if none has it, never.

* `read_right`: the names behind the call get what the function stored, if each buffer has a word of its own.
* `old_words`: what the block had before does not matter. So the calls can share it.
* `give_sound`: behind the call every buffer has one name again.
* `same_word_unsound`: with one word for two buffers, two names have the same buffer.
* `late_read_unsound`: the same if the words of a call are read behind the next call.
* `missing_store_unsound`: the same if one way out of the function does not store its buffer.

These are theorems about a model of the rule, not about the compiler's source.
-/

set_option autoImplicit false
set_option warningAsError true

namespace Fire.GiveBack

/-- A buffer that comes back: the number of its word and the buffer that the function puts there. -/
structure Back where
  word : Nat
  buffer : Nat

abbrev Block := Nat → Nat

/-- The function stores its buffers, one after the other. -/
def store (m : Block) : List Back → Block
  | [] => m
  | x :: l => store (fun w => if w = x.word then x.buffer else m w) l

/-- The caller reads the words. -/
def read (m : Block) (l : List Back) : List Nat := l.map fun x => m x.word

theorem store_other (l : List Back) : ∀ (m : Block) (w : Nat), w ∉ l.map Back.word → store m l w = m w := by
  induction l with
  | nil => intro m w _; rfl
  | cons x l ih =>
    intro m w h
    simp only [List.map_cons, List.mem_cons, not_or] at h
    simp only [store]
    rw [ih _ w h.2]
    simp [h.1]

/-- Each name gets the buffer that the function stored for it. -/
theorem read_right (l : List Back) : ∀ (m : Block), (l.map Back.word).Nodup →
    read (store m l) l = l.map Back.buffer := by
  induction l with
  | nil => intro m _; rfl
  | cons x l ih =>
    intro m h
    simp only [List.map_cons, List.nodup_cons] at h
    have first : store m (x :: l) x.word = x.buffer := by
      simp only [store]
      rw [store_other l _ _ h.1]
      simp
    have rest := ih (fun w => if w = x.word then x.buffer else m w) h.2
    simp only [read, List.map_cons, first]
    exact congrArg (x.buffer :: ·) rest

/-- What the block had before does not matter. -/
theorem old_words (l : List Back) (m m' : Block) (h : (l.map Back.word).Nodup) :
    read (store m l) l = read (store m' l) l := by
  rw [read_right l m h, read_right l m' h]

/-- `rest` are the buffers that the call did not take. The function cannot reach them, so it stores others, each once:
behind the call every buffer has one name. -/
theorem give_sound (rest : List Nat) (l : List Back) (m : Block) (words : (l.map Back.word).Nodup)
    (own : rest.Nodup) (once : (l.map Back.buffer).Nodup) (others : ∀ b ∈ l.map Back.buffer, b ∉ rest) :
    (read (store m l) l ++ rest).Nodup := by
  rw [read_right l m words, List.nodup_append]
  exact ⟨once, own, fun a ha b hb e => others a ha (e ▸ hb)⟩

/-- Two buffers in one word: both names get the second one, and the first is lost. -/
theorem same_word_unsound : ∃ (l : List Back) (m : Block),
    (l.map Back.buffer).Nodup ∧ ¬ (read (store m l) l).Nodup :=
  ⟨[⟨2, 7⟩, ⟨2, 8⟩], fun _ => 0, by decide, by decide⟩

/-- Two calls that share a block, and the words of the first are read behind the second. -/
theorem late_read_unsound : ∃ (a b : List Back) (m : Block),
    (a.map Back.word).Nodup ∧ (b.map Back.word).Nodup ∧ (a.map Back.buffer ++ b.map Back.buffer).Nodup ∧
    ¬ (read (store (store m a) b) a ++ read (store (store m a) b) b).Nodup :=
  ⟨[⟨2, 7⟩], [⟨2, 8⟩], fun _ => 0, by decide, by decide, by decide, by decide⟩

/-- The first call hands back buffer 7. A way out of the second function stores nothing: its name gets 7 as well. -/
theorem missing_store_unsound : ∃ (a b : List Back) (m : Block),
    (a.map Back.word).Nodup ∧ (b.map Back.word).Nodup ∧
    ¬ (read (store m a) a ++ read (store (store m a) []) b).Nodup :=
  ⟨[⟨2, 7⟩], [⟨2, 8⟩], fun _ => 0, by decide, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``store_other, ``read_right, ``old_words, ``give_sound, ``same_word_unsound, ``late_read_unsound,
    ``missing_store_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.GiveBack: audited {thms.length} theorems"

run_cmd auditAll

end Fire.GiveBack
