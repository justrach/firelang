import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness theorems and negative counterexamples for the checks that a program makes when it
-- runs (bootstrap/stops.fire: rcCo, rcIx) and for the register code of a stop (bootstrap/xloop.fire and
-- loop.fire: stNr, xlNs/lNs, xlCf/lCf, xlWf/xFc).
--
-- Scope: the rules, not the text of the compiler (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.Stops

/-! ### The conditions: they hold exactly if the result does not fit -/

/-- `z := x +% y; z < x`. -/
theorem add_check (x y : BitVec 64) : x + y < x ↔ 2 ^ 64 ≤ x.toNat + y.toNat := by
  rw [BitVec.lt_def, BitVec.toNat_add]
  have := x.isLt; have := y.isLt; omega

/-- The same with the other operand: `xlWf` accepts both. -/
theorem add_check_right (x y : BitVec 64) : x + y < y ↔ 2 ^ 64 ≤ x.toNat + y.toNat := by
  rw [BitVec.lt_def, BitVec.toNat_add]
  have := x.isLt; have := y.isLt; omega

/-- With `<=` the program would stop at `x + 0`; and the carry says nothing about a third number. -/
theorem add_check_unsound :
    (∃ x y : BitVec 64, x + y ≤ x ∧ x.toNat + y.toNat < 2 ^ 64) ∧
    (∃ x y z : BitVec 64, x + y < z ∧ x.toNat + y.toNat < 2 ^ 64) :=
  ⟨⟨1, 0, by decide, by decide⟩, ⟨1, 1, 9, by decide, by decide⟩⟩

theorem sub_check (x y : BitVec 64) (h : ¬ x < y) : (x - y).toNat = x.toNat - y.toNat := by
  rw [BitVec.lt_def] at h
  rw [BitVec.toNat_sub]
  have := x.isLt; have := y.isLt; omega

/-- A factor that is a constant: `x > (2^64-1) / c`. -/
theorem mul_const_check (x c : Nat) (hc : 0 < c) : (2 ^ 64 - 1) / c < x ↔ 2 ^ 64 ≤ x * c := by
  rw [Nat.div_lt_iff_lt_mul hc]; omega

/-- Two factors: `(x | y) >> 32 != 0 && x != 0 && (x *% y) / x != y`. -/
def mulStops (x y : Nat) : Prop := (x ||| y) / 2 ^ 32 ≠ 0 ∧ x ≠ 0 ∧ x * y % 2 ^ 64 / x ≠ y

theorem mul_check (x y : Nat) : mulStops x y ↔ 2 ^ 64 ≤ x * y := by
  constructor
  · intro ⟨_, h0, h⟩
    apply Classical.byContradiction
    intro hlt
    apply h
    rw [Nat.mod_eq_of_lt (by omega)]
    exact Nat.mul_div_cancel_left y (by omega)
  · intro h
    refine ⟨?_, ?_, ?_⟩
    · intro hz
      have hor : x ||| y < 2 ^ 32 := by omega
      have hx : x < 2 ^ 32 := Nat.lt_of_le_of_lt Nat.left_le_or hor
      have hy : y < 2 ^ 32 := Nat.lt_of_le_of_lt Nat.right_le_or hor
      have : x * y < 2 ^ 32 * 2 ^ 32 := Nat.mul_lt_mul'' hx hy
      omega
    · intro hz; subst hz; simp at h
    · intro he
      have h1 : x * y % 2 ^ 64 / x * x ≤ x * y % 2 ^ 64 := Nat.div_mul_le_self _ _
      rw [he, Nat.mul_comm] at h1
      have h2 : x * y % 2 ^ 64 < 2 ^ 64 := Nat.mod_lt _ (by decide)
      omega

/-- Asking for `x` alone, or for both factors, misses an overflow. -/
theorem mul_check_unsound :
    ∃ x y : Nat, 2 ^ 64 ≤ x * y ∧ ¬ (x / 2 ^ 32 ≠ 0 ∧ y / 2 ^ 32 ≠ 0) := ⟨2 ^ 40, 2 ^ 30, by decide, by decide⟩

/-- `w` bytes at place `i` of `m` bytes: `m < w || i > m -% w`. -/
theorem index_check (i m w : BitVec 64) (h : ¬ (m < w ∨ m - w < i)) : i.toNat + w.toNat ≤ m.toNat := by
  rw [BitVec.lt_def, BitVec.lt_def, BitVec.toNat_sub] at h
  have := i.isLt; have := m.isLt; have := w.isLt; omega

/-- Without the first test `m -% w` wraps. -/
theorem index_check_unsound : ∃ i m w : BitVec 64, ¬ (m - w < i) ∧ ¬ i.toNat + w.toNat ≤ m.toNat :=
  ⟨5, 3, 8, by decide, by decide⟩

/-! ### stNr: an expression that never gives a value -/

inductive E where
  | val (x : Nat)
  | exit
  | call (f : Nat)
  | seq (a b : E)
  | ite (c a b : E)

inductive R where
  | value (x : Nat)
  | ended
  | running

/-- `fuel` steps of calls. `running` is a program that is not done yet. -/
def eval (defs : Nat → E) : Nat → E → R
  | _, .val x => .value x
  | _, .exit => .ended
  | 0, .call _ => .running
  | n + 1, .call f => eval defs n (defs f)
  | n, .seq a b => match eval defs n a with | .value _ => eval defs n b | r => r
  | n, .ite c a b => match eval defs n c with | .value x => if x = 0 then eval defs n b else eval defs n a | r => r
termination_by n e => (n, sizeOf e)

/-- The test of the compiler, seen through `n` calls. -/
def never (defs : Nat → E) : Nat → E → Bool
  | _, .val _ => false
  | _, .exit => true
  | 0, .call _ => false
  | n + 1, .call f => never defs n (defs f)
  | n, .seq _ b => never defs n b
  | n, .ite _ a b => never defs n a && never defs n b
termination_by n e => (n, sizeOf e)

theorem never_sound (defs : Nat → E) (n : Nat) (e : E) (h : never defs n e = true) :
    ∀ fuel x, eval defs fuel e ≠ .value x := by
  induction n, e using never.induct defs with
  | case1 => simp [never] at h
  | case2 => intro fuel x; simp [eval]
  | case3 => simp [never] at h
  | case4 n f ih =>
    rw [never] at h
    intro fuel x
    cases fuel with
    | zero => simp [eval]
    | succ k => rw [eval]; exact ih h k x
  | case5 n a b ih =>
    rw [never] at h
    intro fuel x
    rw [eval]
    split
    · exact ih h fuel x
    · rename_i r hr; intro he; exact hr x he
  | case6 n c a b iha ihb =>
    rw [never, Bool.and_eq_true] at h
    intro fuel x
    rw [eval]
    split
    · split
      · exact ihb h.2 fuel x
      · exact iha h.1 fuel x
    · rename_i r hr; intro he; exact hr x he

/-- One arm that comes back is enough to come back. -/
theorem never_one_arm_unsound :
    ∃ (defs : Nat → E) (c a b : E), never defs 1 a = true ∧ ∃ x, eval defs 1 (.ite c a b) = .value x :=
  ⟨fun _ => .exit, .val 0, .exit, .val 7, by simp [never], 7, by simp [eval]⟩

/-! ### Registers: a call that never comes back needs none saved -/

/-- What the machine does: `none` if the program ended in the call, else the registers behind it. -/
def callThen (f : (Nat → Nat) → Option (Nat → Nat)) (save : (Nat → Nat) → (Nat → Nat) → (Nat → Nat)) (s : Nat → Nat) :
    Option (Nat → Nat) := (f s).map (save s)

theorem unsaved_sound (f : (Nat → Nat) → Option (Nat → Nat)) (h : ∀ s, f s = none)
    (save save' : (Nat → Nat) → (Nat → Nat) → (Nat → Nat)) (s : Nat → Nat) :
    callThen f save s = callThen f save' s := by simp [callThen, h]

/-- A call that does come back may change what the loop still needs. -/
theorem unsaved_unsound :
    ∃ (f : (Nat → Nat) → Option (Nat → Nat)) (s : Nat → Nat),
      callThen f (fun old _ => old) s ≠ callThen f (fun _ new => new) s := by
  refine ⟨fun _ => some fun _ => 1, fun _ => 0, ?_⟩
  intro h
  simp [callThen] at h
  exact absurd (congrFun h 0) (by decide)

/-! ### Code that moves to the end of the function -/

/-- An instruction changes the registers and says where to go on: at a place, or right behind itself. -/
structure Instr (σ : Type) where
  act : σ → σ
  jump : σ → Option Nat

def step {σ : Type} (code : Nat → Instr σ) (c : Nat × σ) : Nat × σ :=
  (((code c.1).jump c.2).getD (c.1 + 1), (code c.1).act c.2)

def steps {σ : Type} (code : Nat → Instr σ) : Nat → Nat × σ → Nat × σ
  | 0, c => c
  | n + 1, c => steps code n (step code c)

/-- `at'` is the new place of every instruction. If each does the same as before and goes on at the new
    place of what came after it, the whole program does the same: the jump turned round, the jumps back
    into the loop, and the code that is moved as a block. -/
theorem moved_sound {σ : Type} (code code' : Nat → Instr σ) (at' : Nat → Nat)
    (h : ∀ p s, step code' (at' p, s) = (at' (step code (p, s)).1, (step code (p, s)).2)) (n : Nat) :
    ∀ p s, steps code' n (at' p, s) = (at' (steps code n (p, s)).1, (steps code n (p, s)).2) := by
  induction n with
  | zero => intro p s; rfl
  | succ k ih =>
    intro p s
    rw [steps, steps, h]
    exact ih _ _

/-- A block that can run past its end must not move: behind it there is other code now. That is why
    `xlNs` moves only code that ends with a call that never comes back. -/
theorem moved_falls_through_unsound :
    ∃ (code code' : Nat → Instr Nat) (at' : Nat → Nat),
      (∀ p, (code' (at' p)).act = (code p).act ∧ ∀ s, (code' (at' p)).jump s = ((code p).jump s).map at') ∧
      steps code' 2 (at' 0, 0) ≠ (at' (steps code 2 (0, 0)).1, (steps code 2 (0, 0)).2) := by
  let swap : Nat → Nat := fun p => if p = 1 then 5 else if p = 5 then 1 else p
  refine ⟨fun p => ⟨fun s => s + p, fun _ => none⟩, fun p => ⟨fun s => s + swap p, fun _ => none⟩, swap, ?_, ?_⟩
  · intro p
    refine ⟨?_, fun _ => rfl⟩
    have : swap (swap p) = p := by
      by_cases h1 : p = 1
      · simp [swap, h1]
      · by_cases h5 : p = 5
        · simp [swap, h5]
        · simp [swap, h1, h5]
    simp [this]
  · simp [steps, step, swap]

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``add_check, ``add_check_right, ``add_check_unsound, ``sub_check, ``mul_const_check, ``mul_check,
    ``mul_check_unsound, ``index_check, ``index_check_unsound, ``never_sound, ``never_one_arm_unsound, ``unsaved_sound,
    ``unsaved_unsound, ``moved_sound, ``moved_falls_through_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.Stops: audited {thms.length} theorems"

run_cmd auditAll

end Fire.Stops
