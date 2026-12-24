import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness of the order of arms: `swI` and `swL` in bootstrap/fold.fire, for both
-- architectures.
--
-- The invariants:
--   1. `swI` turns a condition of comparisons under && and || into its opposite. The operands are
--      evaluated in the same order and as often as before, so an index is still tested before the
--      byte is read, and a write in an operand happens as before.
--   2. `swL` only exchanges the arms of an `if` whose condition it turns. Which ones it takes
--      (`swG`, `swM`) decides about speed and never about the result.
-- The operands of a comparison are words or Nats, which are ordered: Floats are compared with
-- Float.cmp, whose result is a word.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.ArmOrder

-- An operand may read and write the state.
abbrev Operand (S : Type) := S → Nat × S

-- The numbers of the operations in the syntax tree: 15 to 20 are = != < <= > >=.
inductive Cond (S : Type) where
  | cmp (op : Nat) (a b : Operand S)
  | and (p q : Cond S)
  | or (p q : Cond S)

def holds (op x y : Nat) : Bool :=
  if op = 15 then x == y else if op = 16 then x != y else if op = 17 then decide (x < y)
  else if op = 18 then decide (x ≤ y) else if op = 19 then decide (x > y) else decide (x ≥ y)

def eval {S : Type} : Cond S → S → Bool × S
  | .cmp op a b, s => (holds op (a s).1 (b (a s).2).1, (b (a s).2).2)
  | .and p q, s => if (eval p s).1 then eval q (eval p s).2 else (false, (eval p s).2)
  | .or p q, s => if (eval p s).1 then (true, (eval p s).2) else eval q (eval p s).2

-- What `swI(c,false)` asks for.
def Turns {S : Type} : Cond S → Prop
  | .cmp op _ _ => 14 < op ∧ op < 21
  | .and p q => Turns p ∧ Turns q
  | .or p q => Turns p ∧ Turns q

-- What `swI(c,true)` writes.
def turn {S : Type} : Cond S → Cond S
  | .cmp op a b => .cmp ((if op < 17 then 31 else 37) - op) a b
  | .and p q => .or (turn p) (turn q)
  | .or p q => .and (turn p) (turn q)

theorem holds_turned (op x y : Nat) (h : 14 < op ∧ op < 21) :
    holds ((if op < 17 then 31 else 37) - op) x y = !(holds op x y) := by
  have : op = 15 ∨ op = 16 ∨ op = 17 ∨ op = 18 ∨ op = 19 ∨ op = 20 := by omega
  rcases this with rfl | rfl | rfl | rfl | rfl | rfl <;> simp [holds, bne] <;> (try rw [← decide_not]) <;>
    (try exact decide_eq_decide.mpr (by omega))

theorem turn_sound {S : Type} (c : Cond S) (h : Turns c) (s : S) :
    eval (turn c) s = (!(eval c s).1, (eval c s).2) := by
  induction c generalizing s with
  | cmp op a b => simp only [turn, eval, holds_turned op _ _ h]
  | and p q ihp ihq =>
    simp only [turn, eval, ihp h.1 s]
    cases (eval p s).1 <;> simp [ihq h.2]
  | or p q ihp ihq =>
    simp only [turn, eval, ihp h.1 s]
    cases (eval p s).1 <;> simp [ihq h.2]

-- The body of a loop: a way ends with a result or with the state of the next round.
inductive Body (S : Type) where
  | done (v : S → Nat)
  | again (f : S → S)
  | let_ (f : S → S) (b : Body S)
  | ite (c : Cond S) (a b : Body S)

inductive Out (S : Type) where
  | value (v : Nat)
  | next (s : S)

def run {S : Type} : Body S → S → Out S
  | .done v, s => .value (v s)
  | .again f, s => .next (f s)
  | .let_ f b, s => run b (f s)
  | .ite c a b, s => if (eval c s).1 then run a (eval c s).2 else run b (eval c s).2

-- `swL` with any choice of the places. The arms are exchanged first, then the pass goes on into both.
def order {S : Type} (pick : Cond S → Body S → Body S → Bool) : Body S → Body S
  | .ite c a b => if pick c a b then .ite (turn c) (order pick b) (order pick a) else .ite c (order pick a) (order pick b)
  | .let_ f b => .let_ f (order pick b)
  | b => b

theorem order_sound {S : Type} (pick : Cond S → Body S → Body S → Bool) (ok : ∀ c a b, pick c a b = true → Turns c)
    (b : Body S) (s : S) : run (order pick b) s = run b s := by
  induction b generalizing s with
  | done v => rfl
  | again f => rfl
  | let_ f b ih => exact ih (f s)
  | ite c a b iha ihb =>
    simp only [order]
    split
    · next h =>
      simp only [run, turn_sound c (ok c a b h), iha, ihb]
      cases (eval c s).1 <;> simp
    · simp only [run, iha, ihb]

def rounds {S : Type} (b : Body S) : Nat → S → Option Nat
  | 0, _ => none
  | n + 1, s => match run b s with
    | .value v => some v
    | .next t => rounds b n t

-- The loop returns the same after the same number of rounds, or runs on as before.
theorem loop_sound {S : Type} (pick : Cond S → Body S → Body S → Bool) (ok : ∀ c a b, pick c a b = true → Turns c)
    (b : Body S) (n : Nat) (s : S) : rounds (order pick b) n s = rounds b n s := by
  induction n generalizing s with
  | zero => rfl
  | succ n ih => simp only [rounds, order_sound pick ok b s]; cases run b s <;> simp [ih]

-- Why: the first arm lies behind the test, and the way to the second takes a branch. The way through
-- the second arm takes one branch less when the arms are exchanged.
def branches {S : Type} : Body S → S → Nat
  | .ite c a b, s => if (eval c s).1 then branches a (eval c s).2 else branches b (eval c s).2 + 1
  | .let_ f b, s => branches b (f s)
  | _, _ => 0

theorem branches_turned {S : Type} (c : Cond S) (a b : Body S) (s : S) (h : Turns c) (second : (eval c s).1 = false) :
    branches (.ite (turn c) b a) s + 1 = branches (.ite c a b) s := by
  simp [branches, turn_sound c h, second]

def word (x : Nat) : Operand Nat := fun s => (x, s)

-- Comparisons turned round under the same `&&`: with one side true and one false both are false.
theorem same_connective_counterexample :
    ∃ p q : Cond Nat, Turns p ∧ Turns q ∧ (eval (.and (turn p) (turn q)) 0).1 ≠ !(eval (.and p q) 0).1 :=
  ⟨.cmp 15 (word 1) (word 1), .cmp 15 (word 1) (word 2), ⟨by decide, by decide⟩, ⟨by decide, by decide⟩, by decide⟩

-- The opposite of x > L is x <= L. With x < L the index L itself takes the wrong arm.
theorem strict_counterexample : ∃ x l : Nat, holds 17 x l ≠ !(holds 19 x l) := ⟨5, 5, by decide⟩

-- The sides exchanged as well: `i >= n || read i` would read at i before the test. The state counts the reads.
theorem side_order_counterexample :
    ∃ p q : Cond Nat, Turns p ∧ Turns q ∧ eval (.and (turn q) (turn p)) 0 ≠ (!(eval (.or p q) 0).1, (eval (.or p q) 0).2) :=
  ⟨.cmp 20 (word 5) (word 5), .cmp 15 (fun s => (0, s + 1)) (word 0), ⟨by decide, by decide⟩, ⟨by decide, by decide⟩, by decide⟩

-- Values without an order, like NaN (none here), have no comparison that is the opposite of `<`.
theorem unordered_counterexample :
    ∃ x y : Option Nat, let lt := fun a b : Option Nat => match a, b with | some a, some b => decide (a < b) | _, _ => false
      let ge := fun a b : Option Nat => match a, b with | some a, some b => decide (a ≥ b) | _, _ => false
      ge x y ≠ !(lt x y) :=
  ⟨none, some 1, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``holds_turned, ``turn_sound, ``order_sound, ``loop_sound, ``branches_turned, ``same_connective_counterexample,
    ``strict_counterexample, ``side_order_counterexample, ``unordered_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.ArmOrder: audited {thms.length} theorems"

run_cmd auditAll

end Fire.ArmOrder
