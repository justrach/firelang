import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness theorems and negative counterexamples for using a stack slot again
-- (bootstrap/frame.fire: cgPlan/cgBack/cgHeld). The planner walks an expression in the order in which its code
-- runs. Every value gets the next free slot. The arms of an `if` and its condition begin at the same slot, and
-- behind a `let` only the slot of its value stays taken.
--
-- Scope: the rules, not the text of frame.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.SlotReuse

/-- Expressions. A `var i` is the i-th name counted from the innermost `let`. -/
inductive E where
  | lit (n : Nat)
  | var (i : Nat)
  | op (f : Nat → Nat → Nat) (l r : E)
  | bind (v b : E)
  | cond (c a b : E)

/-- What an expression means. -/
def eval (env : List Nat) : E → Nat
  | .lit n => n
  | .var i => env.getD i 0
  | .op f l r => f (eval env l) (eval env r)
  | .bind v b => eval (eval env v :: env) b
  | .cond c a b => if eval env c ≠ 0 then eval env a else eval env b

abbrev Mem := Nat → Nat
def write (m : Mem) (s v : Nat) : Mem := fun p => if p = s then v else m p

/-- One past the highest slot that the plan of an expression uses from `b` on (cell 342). -/
def high (b : Nat) : E → Nat
  | .lit _ => b + 1
  | .var _ => b
  | .op _ l r => max (high b l) (high (high b l) r) + 1
  | .bind v e => max (high (b + 1) v) (high (b + 1) e)
  | .cond c l r => max (high b c) (max (high b l) (high b r)) + 1

/-- The slot with the value of an expression whose plan begins at `b`; `at_` has the slots of the names. -/
def slot (at_ : List Nat) (b : Nat) : E → Nat
  | .lit _ => b
  | .var i => at_.getD i 0
  | .op _ l r => max (high b l) (high (high b l) r)
  | .bind _ e => slot (b :: at_) (b + 1) e
  | .cond c l r => max (high b c) (max (high b l) (high b r))

/-- The code: the slots after it has run. -/
def run (at_ : List Nat) (b : Nat) : E → Mem → Mem
  | .lit n, m => write m b n
  | .var _, m => m
  | .op f l r, m =>
    let m1 := run at_ b l m
    let m2 := run at_ (high b l) r m1
    write m2 (slot at_ b (.op f l r)) (f (m2 (slot at_ b l)) (m2 (slot at_ (high b l) r)))
  | .bind v e, m =>
    let m1 := run at_ (b + 1) v m
    run (b :: at_) (b + 1) e (write m1 b (m1 (slot at_ (b + 1) v)))
  | .cond c l r, m =>
    let m1 := run at_ b c m
    let t := slot at_ b (.cond c l r)
    if m1 (slot at_ b c) ≠ 0 then
      let m2 := run at_ b l m1; write m2 t (m2 (slot at_ b l))
    else
      let m2 := run at_ b r m1; write m2 t (m2 (slot at_ b r))

theorem high_ge (e : E) : ∀ b, b ≤ high b e := by
  induction e with
  | lit n => intro b; simp [high]
  | var i => intro b; simp [high]
  | op f l r hl _ => intro b; have := hl b; simp only [high]; omega
  | bind v e hv _ => intro b; have := hv (b + 1); simp only [high]; omega
  | cond c l r hc _ _ => intro b; have := hc b; simp only [high]; omega

/-- Names that are in use lie below the first free slot, and an expression uses only such names. -/
def Below (at_ : List Nat) (b : Nat) : Prop := 0 < b ∧ ∀ s ∈ at_, s < b

theorem getD_lt {at_ : List Nat} {b : Nat} (h : Below at_ b) (i : Nat) : at_.getD i 0 < b := by
  by_cases hi : i < at_.length
  · simp [List.getD, hi]
    exact h.2 _ (List.getElem_mem hi)
  · simp [List.getD, Nat.le_of_not_lt hi]
    exact h.1

theorem slot_lt (e : E) : ∀ (at_ : List Nat) (b : Nat), Below at_ b → slot at_ b e < high b e := by
  induction e with
  | lit n => intro at_ b _; simp [slot, high]
  | var i => intro at_ b h; exact getD_lt h i
  | op f l r _ _ => intro at_ b _; simp only [slot, high]; omega
  | bind v e _ he =>
    intro at_ b h
    have := he (b :: at_) (b + 1) ⟨by omega, by
      intro s hs
      rcases List.mem_cons.mp hs with rfl | hs
      · omega
      · have := h.2 s hs; omega⟩
    simp only [slot, high]; omega
  | cond c l r _ _ _ => intro at_ b _; simp only [slot, high]; omega

/-- Code never writes below the slot where its plan begins: every name in use keeps its value. -/
theorem run_keeps (e : E) : ∀ (at_ : List Nat) (b : Nat) (m : Mem) (p : Nat), p < b → run at_ b e m p = m p := by
  induction e with
  | lit n => intro at_ b m p hp; simp [run, write]; omega
  | var i => intro at_ b m p _; rfl
  | op f l r hl hr =>
    intro at_ b m p hp
    have hb := high_ge l b
    have hne : p ≠ slot at_ b (.op f l r) := by simp only [slot]; omega
    simp only [run, write, ite_eq_right hne]
    rw [hr at_ (high b l) _ p (by omega), hl at_ b _ p hp]
  | bind v e hv he =>
    intro at_ b m p hp
    simp only [run]
    rw [he (b :: at_) (b + 1) _ p (by omega)]
    simp only [write, ite_eq_right (show p ≠ b by omega)]
    exact hv at_ (b + 1) m p (by omega)
  | cond c l r hc hl hr =>
    intro at_ b m p hp
    have hb := high_ge c b
    have hne : p ≠ slot at_ b (.cond c l r) := by simp only [slot]; omega
    simp only [run]
    split
    · simp only [write, ite_eq_right hne]; rw [hl at_ b _ p hp, hc at_ b _ p hp]
    · simp only [write, ite_eq_right hne]; rw [hr at_ b _ p hp, hc at_ b _ p hp]

/-- The slots of the names hold their values. -/
def Holds (at_ env : List Nat) (m : Mem) : Prop := ∀ i, m (at_.getD i 0) = env.getD i 0

/-- Slot reuse is sound: the code computes the value of the expression into its slot. -/
theorem reuse_sound (e : E) : ∀ (at_ env : List Nat) (b : Nat) (m : Mem),
    Below at_ b → Holds at_ env m → run at_ b e m (slot at_ b e) = eval env e := by
  induction e with
  | lit n => intro at_ env b m _ _; simp [run, slot, write, eval]
  | var i => intro at_ env b m _ h; exact h i
  | op f l r hl hr =>
    intro at_ env b m hb h
    have h1 := hl at_ env b m hb h
    have hge := high_ge l b
    have hb2 : Below at_ (high b l) := ⟨by have := hb.1; omega, fun s hs => by have := hb.2 s hs; omega⟩
    have h2 := hr at_ env (high b l) (run at_ b l m) hb2 (fun i => by
      rw [run_keeps l at_ b m _ (getD_lt hb i)]; exact h i)
    simp only [run, write, ite_true, eval]
    rw [run_keeps r at_ (high b l) _ _ (slot_lt l at_ b hb), h1, h2]
  | bind v e hv he =>
    intro at_ env b m hb h
    have hb1 : Below at_ (b + 1) := ⟨by omega, fun s hs => by have := hb.2 s hs; omega⟩
    have h1 := hv at_ env (b + 1) m hb1 h
    simp only [run, slot, eval]
    apply he (b :: at_) (eval env v :: env) (b + 1)
    · refine ⟨by omega, fun s hs => ?_⟩
      rcases List.mem_cons.mp hs with rfl | hs
      · omega
      · have := hb.2 s hs; omega
    · intro i
      cases i with
      | zero => simp [write, h1]
      | succ i =>
        have hlt := getD_lt hb i
        have : ¬ at_.getD i 0 = b := by omega
        simp only [List.getD_cons_succ, write, ite_eq_right this]
        rw [run_keeps v at_ (b + 1) m _ (by omega)]; exact h i
  | cond c l r hc hl hr =>
    intro at_ env b m hb h
    have h1 := hc at_ env b m hb h
    have hk : Holds at_ env (run at_ b c m) := fun i => by
      rw [run_keeps c at_ b m _ (getD_lt hb i)]; exact h i
    simp only [run, eval, h1]
    split
    · simp only [write, ite_true]; exact hl at_ env b _ hb hk
    · simp only [write, ite_true]; exact hr at_ env b _ hb hk

/-- `bench/miscompiled/offset_seen_through.fire`: the address `base + x * 8` for `let off := x * 8` ran the code of `x`
    a second time, at its old slot, where the value of the next name is by then. -/
theorem second_evaluation_unsound :
    ∃ (x v : E) (b : Nat) (at_ : List Nat) (m : Mem),
      Below at_ b ∧
      -- the slot of `x` inside of `let off := x * 8` is above that of `off` ...
      let inner := run at_ (b + 1) (.op (· * ·) x (.lit 8)) m
      let m1 := write inner b (inner (slot at_ (b + 1) (.op (· * ·) x (.lit 8))))
      -- ... and the next name takes it
      let m2 := run (b :: at_) (b + 1) (.bind v (.var 0)) m1
      m2 (b + 1) = eval [] v ∧ run at_ (b + 1) x m2 (b + 1) ≠ eval [] v := by
  refine ⟨.lit 3, .lit 5, 1, [], fun _ => 0, ⟨by omega, by simp⟩, ?_⟩
  simp [run, slot, high, write, eval]

/-- Going back to the first slot behind the left operand, too, loses its value. -/
theorem reuse_between_operands_unsound :
    ∃ (l r : E) (b : Nat) (m : Mem),
      run [] b r (run [] b l m) (slot [] b l) ≠ eval [] l := by
  refine ⟨.lit 3, .lit 5, 1, fun _ => 0, ?_⟩
  simp [run, slot, write, eval]

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``run_keeps, ``slot_lt, ``reuse_sound, ``second_evaluation_unsound, ``reuse_between_operands_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.SlotReuse: audited {thms.length} theorems"

run_cmd auditAll

end Fire.SlotReuse
