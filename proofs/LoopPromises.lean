import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Why a loop with `decreases` may use its own `ensures` (bootstrap/proof.fire, smMe,
-- smCC and smLa). A body is a tree: it returns, or calls itself with an argument and
-- goes on with the result. `Checked` is what the compiler asks Z3 about each path: a call
-- meets `requires` and has a smaller measure, and `ensures` then holds of its result.
--
-- `loop_promise` says that such a loop ends, from every argument that meets `requires`, and
-- keeps `ensures`. `measure_is_needed` and `requires_is_needed` show a false promise for each
-- check that is left out. `fact_outside` and `path_is_needed` are about smLa, which
-- repeats a fact after the branch that made the call.
--
-- This is a model of the rule, not of proof.fire's text or of Z3. Here `ensures` is a fixed
-- relation between an argument and a result, and a body changes no memory. The compiler also
-- accepts loops that write slices or use services: seTe makes each unknown result in a
-- clause depend on that call. Tests cover this (bench/check_loop_promises.py), not this file.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopPromises

inductive Body (α β : Type) where
  | ret (b : β)
  | call (a : α) (k : β → Body α β)

variable {α β : Type}

-- Run a body with at most n nested or later calls. `none` means not finished yet.
def run (body : α → Body α β) : Nat → Body α β → Option β
  | _, .ret b => some b
  | 0, .call _ _ => none
  | n + 1, .call a k => match run body n (body a) with
    | none => none
    | some r => run body n (k r)

def Checked (Pre : α → Prop) (Post : α → β → Prop) (m : α → Nat) (bound : Nat) (goal : β → Prop) : Body α β → Prop
  | .ret b => goal b
  | .call a k => Pre a ∧ m a < bound ∧ ∀ r, Post a r → Checked Pre Post m bound goal (k r)

theorem run_more (body : α → Body α β) (n : Nat) : ∀ (t : Body α β) (r : β), run body n t = some r → run body (n + 1) t = some r := by
  induction n with
  | zero => intro t r h; cases t with
    | ret b => simpa [run] using h
    | call a k => simp [run] at h
  | succ n ih => intro t r h; cases t with
    | ret b => simpa [run] using h
    | call a k =>
      rw [run] at h
      split at h
      · simp at h
      · next v hv => rw [run, ih _ _ hv]; exact ih _ _ h

theorem run_le (body : α → Body α β) (t : Body α β) (r : β) {n p : Nat} (h : run body n t = some r) (le : n ≤ p) : run body p t = some r := by
  induction le with
  | refl => exact h
  | step _ ih => exact run_more body _ t r ih

-- More fuel never changes a result, so "the result" is well defined.
theorem run_unique (body : α → Body α β) (t : Body α β) {n p : Nat} {r s : β} (h : run body n t = some r) (g : run body p t = some s) : r = s := by
  have a := run_le body t r h (Nat.le_max_left n p)
  have b := run_le body t s g (Nat.le_max_right n p)
  exact Option.some.inj (a.symm.trans b)

theorem loop_promise (body : α → Body α β) (Pre : α → Prop) (Post : α → β → Prop) (m : α → Nat)
    (checked : ∀ x, Pre x → Checked Pre Post m (m x) (Post x) (body x)) :
    ∀ x, Pre x → ∃ n r, run body n (body x) = some r ∧ Post x r := by
  suffices all : ∀ bound x, m x < bound → Pre x → ∃ n r, run body n (body x) = some r ∧ Post x r from
    fun x pre => all (m x + 1) x (Nat.lt_succ_self _) pre
  intro bound
  induction bound with
  | zero => intro x h; exact absurd h (Nat.not_lt_zero _)
  | succ bound ih =>
    intro x small pre
    have walk : ∀ t : Body α β, Checked Pre Post m (m x) (Post x) t → ∃ n r, run body n t = some r ∧ Post x r := by
      intro t
      induction t with
      | ret b => intro h; exact ⟨0, b, rfl, h⟩
      | call a k step =>
        intro ⟨pa, less, rest⟩
        obtain ⟨n, r, hr, post⟩ := ih a (Nat.lt_of_lt_of_le less (Nat.le_of_lt_succ small)) pa
        obtain ⟨p, s, hs, goal⟩ := step r (rest r post)
        refine ⟨max n p + 1, s, ?_, goal⟩
        rw [run, run_le body (body a) r hr (Nat.le_max_left n p)]
        exact run_le body (k r) s hs (Nat.le_max_right n p)
    exact walk (body x) (checked x pre)

-- Without the measure, a loop that never ends may promise anything.
def CheckedNoMeasure (Pre : α → Prop) (Post : α → β → Prop) (goal : β → Prop) : Body α β → Prop
  | .ret b => goal b
  | .call a k => Pre a ∧ ∀ r, Post a r → CheckedNoMeasure Pre Post goal (k r)

def spin (n : Nat) : Body Nat Nat := .call n .ret

theorem spin_never_ends (n x : Nat) : run spin n (spin x) = none := by
  induction n generalizing x with
  | zero => rfl
  | succ n ih => simp only [spin, run]; rw [show run spin n (.call x .ret) = none from ih x]

theorem measure_is_needed : ∃ (body : Nat → Body Nat Nat) (Post : Nat → Nat → Prop),
    (∀ x, CheckedNoMeasure (fun _ => True) Post (Post x) (body x)) ∧ ¬ ∃ n r, run body n (body 0) = some r ∧ Post 0 r :=
  ⟨spin, fun _ r => r = 7, fun _ => ⟨trivial, fun _ h => h⟩, fun ⟨n, r, h, _⟩ => by rw [spin_never_ends] at h; cases h⟩

-- Without `requires` at the call, the promise is used where it was never made.
def CheckedNoRequires (Post : α → β → Prop) (m : α → Nat) (bound : Nat) (goal : β → Prop) : Body α β → Prop
  | .ret b => goal b
  | .call a k => m a < bound ∧ ∀ r, Post a r → CheckedNoRequires Post m bound goal (k r)

-- f(n) requires n = 5 and ensures result = 5, but goes on with n - 1.
def off (n : Nat) : Body Nat Nat := if n = 5 then .call 4 .ret else .ret n

theorem requires_is_needed : (∀ x, x = 5 → CheckedNoRequires (fun _ r => r = 5) id (id x) (fun r => r = 5) (off x)) ∧
    ∃ n, run off n (off 5) = some 4 := by
  constructor
  · intro x h; subst h; exact ⟨by decide, fun _ h => h⟩
  · exact ⟨1, by simp [off, run]⟩

-- Outside its branch a fact holds under the condition of the branch: the call was checked there.
theorem fact_outside (f : α → β) (Pre : α → Prop) (Post : α → β → Prop) (promise : ∀ a, Pre a → Post a (f a))
    (path : Prop) (a : α) (checked : path → Pre a) : path → Post a (f a) := fun h => promise a (checked h)

-- Without the condition it is false: h requires x < 10 and ensures x < 10.
theorem path_is_needed : ∃ (f : Nat → Nat) (Pre : Nat → Prop) (Post : Nat → Nat → Prop) (path : Nat → Prop),
    (∀ a, Pre a → Post a (f a)) ∧ (∀ a, path a → Pre a) ∧ ¬ ∀ a, Post a (f a) :=
  ⟨fun _ => 0, (· < 10), fun x _ => x < 10, (· < 10), fun _ h => h, fun _ h => h, fun h => absurd (h 10) (by decide)⟩

end Fire.LoopPromises

open Lean Elab Command in
run_cmd do
  let allowed := [``propext, ``Classical.choice, ``Quot.sound]
  for name in [``Fire.LoopPromises.run_unique, ``Fire.LoopPromises.loop_promise, ``Fire.LoopPromises.fact_outside,
      ``Fire.LoopPromises.measure_is_needed, ``Fire.LoopPromises.requires_is_needed, ``Fire.LoopPromises.path_is_needed] do
    for ax in ← Lean.collectAxioms name do
      unless allowed.contains ax do throwError "{name} depends on {ax}"
