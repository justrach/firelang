import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Soundness of the tree rewrites in bootstrap/fold.fire that give every loop the one shape
-- that the register allocators know, and of inlining small pure helpers:
--   * shNot: the negated test, by turning comparisons around and De Morgan
--   * shTail: a self-call in the then arm, or behind `&&` and `||`, becomes the last else arm,
--     and a loop that answers true or false answers 1 or 0
--   * foldBind / foldCopy: a parameter is replaced by its argument, or by a name that a `let`
--     in front binds to it; the binders of the copy are new names
--
-- Scope: a model of these rewrites, not a proof about bootstrap/fold.fire itself (see
-- docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopShape

abbrev W := BitVec 64

/-! ## 1. Negated tests (`shNot`) -/

inductive Rel where
  | eq | ne | lt | le | gt | ge
  deriving DecidableEq

def Rel.holds : Rel → W → W → Bool
  | .eq, a, b => a == b
  | .ne, a, b => !(a == b)
  | .lt, a, b => decide (a.toNat < b.toNat)
  | .le, a, b => decide (a.toNat ≤ b.toNat)
  | .gt, a, b => decide (b.toNat < a.toNat)
  | .ge, a, b => decide (b.toNat ≤ a.toNat)

def Rel.neg : Rel → Rel
  | .eq => .ne
  | .ne => .eq
  | .lt => .ge
  | .le => .gt
  | .gt => .le
  | .ge => .lt

/-- A test over states `S`. `atom` is any other boolean expression. -/
inductive Test (S : Type) where
  | cmp (r : Rel) (a b : S → W)
  | both (a b : Test S)
  | either (a b : Test S)
  | not (a : Test S)
  | atom (p : S → Bool)

def Test.eval {S : Type} : Test S → S → Bool
  | .cmp r a b, s => r.holds (a s) (b s)
  | .both a b, s => a.eval s && b.eval s
  | .either a b, s => a.eval s || b.eval s
  | .not a, s => !a.eval s
  | .atom p, s => p s

def Test.neg {S : Type} : Test S → Test S
  | .cmp r a b => .cmp r.neg a b
  | .both a b => .either a.neg b.neg
  | .either a b => .both a.neg b.neg
  | .not a => a
  | .atom p => .not (.atom p)

theorem Rel.neg_holds (r : Rel) (a b : W) : r.neg.holds a b = !r.holds a b := by
  cases r
  · rfl
  · simp [Rel.neg, Rel.holds]
  · simp only [Rel.neg, Rel.holds, ← Nat.not_lt, decide_not]
  · simp only [Rel.neg, Rel.holds, ← Nat.not_le, decide_not]
  · simp only [Rel.neg, Rel.holds, ← Nat.not_lt, decide_not]
  · simp only [Rel.neg, Rel.holds, ← Nat.not_le, decide_not]

/-- `shNot` gives a test that holds exactly when the old one does not. -/
theorem neg_sound {S : Type} (t : Test S) (s : S) : t.neg.eval s = !t.eval s := by
  induction t with
  | cmp r a b => exact Rel.neg_holds r (a s) (b s)
  | both a b ha hb => simp [Test.neg, Test.eval, ha, hb]
  | either a b ha hb => simp [Test.neg, Test.eval, ha, hb]
  | not a _ => simp [Test.neg, Test.eval]
  | atom p => rfl

/-- Turning `<` into `>` instead of `>=` is wrong when both sides are equal. -/
theorem neg_lt_as_gt_unsound : Rel.gt.holds 5 5 ≠ !Rel.lt.holds 5 5 := by decide

/-! ## 2. Loop bodies (`shTail`) -/

/-- The tail positions of a loop body over states `S` with results `V`. -/
inductive Tail (S V : Type) where
  | leave (v : S → V)
  | again (next : S → S)
  | bind (f : S → S) (t : Tail S V)
  | ite (c : Test S) (t e : Tail S V)
  | andThen (c : Test S) (t : Tail S V)    -- `c && t`, where `t` holds a self-call
  | orElse (c : Test S) (t : Tail S V)     -- `c || t`

/-- One round, where `rec` runs the following ones. `&&` and `||` do not run their second operand
    when the first decides. -/
def Tail.round {S : Type} (rec : S → Option Bool) : Tail S Bool → S → Option Bool
  | .leave v, s => some (v s)
  | .again f, s => rec (f s)
  | .bind f t, s => t.round rec (f s)
  | .ite c t e, s => if c.eval s then t.round rec s else e.round rec s
  | .andThen c t, s => if c.eval s then t.round rec s else some false
  | .orElse c t, s => if c.eval s then some true else t.round rec s

/-- The shaped body: no `&&` or `||` around a self-call. -/
inductive Shape (S V : Type) where
  | leave (v : S → V)
  | again (next : S → S)
  | bind (f : S → S) (t : Shape S V)
  | ite (c : Test S) (t e : Shape S V)

def Shape.round {S V : Type} (rec : S → Option V) : Shape S V → S → Option V
  | .leave v, s => some (v s)
  | .again f, s => rec (f s)
  | .bind f t, s => t.round rec (f s)
  | .ite c t e, s => if c.eval s then t.round rec s else e.round rec s

def Shape.loops {S V : Type} : Shape S V → Bool
  | .leave _ => false
  | .again _ => true
  | .bind _ t => t.loops
  | .ite _ t e => t.loops || e.loops

def word (b : Bool) : W := if b then 1 else 0

/-- `shTail`: the arm that calls the loop again goes last. -/
def arms {S V : Type} (c : Test S) (t e : Shape S V) : Shape S V :=
  if t.loops && !e.loops then .ite c.neg e t else .ite c t e

def Tail.shape {S : Type} : Tail S Bool → Shape S W
  | .leave v => .leave fun s => word (v s)
  | .again f => .again f
  | .bind f t => .bind f t.shape
  | .ite c t e => arms c t.shape e.shape
  | .andThen c t => arms c t.shape (.leave fun _ => word false)
  | .orElse c t => arms c (.leave fun _ => word true) t.shape

theorem arms_round {S V : Type} (rec : S → Option V) (c : Test S) (t e : Shape S V) (s : S) :
    (arms c t e).round rec s = if c.eval s then t.round rec s else e.round rec s := by
  unfold arms
  split
  · cases h : c.eval s <;> simp [Shape.round, neg_sound, h]
  · rfl

theorem shape_round {S : Type} (rec : S → Option Bool) (t : Tail S Bool) (s : S) :
    t.shape.round (fun x => (rec x).map word) s = (t.round rec s).map word := by
  induction t generalizing s with
  | leave v => rfl
  | again f => rfl
  | bind f t ht => exact ht (f s)
  | ite c t e ht he =>
    simp only [Tail.shape, arms_round, Tail.round, ht, he]
    split <;> rfl
  | andThen c t ht =>
    simp only [Tail.shape, arms_round, Tail.round, ht]
    split <;> rfl
  | orElse c t ht =>
    simp only [Tail.shape, arms_round, Tail.round, ht]
    split <;> rfl

def Tail.run {S : Type} (t : Tail S Bool) : Nat → S → Option Bool
  | 0, _ => none
  | n + 1, s => t.round (t.run n) s

def Shape.run {S V : Type} (t : Shape S V) : Nat → S → Option V
  | 0, _ => none
  | n + 1, s => t.round (t.run n) s

/-- After any number of rounds the shaped loop has the old loop's answer as 1 or 0, and it has one
    exactly when the old loop has one. -/
theorem shape_sound {S : Type} (t : Tail S Bool) (n : Nat) (s : S) :
    t.shape.run n s = (t.run n s).map word := by
  induction n generalizing s with
  | zero => rfl
  | succ n ih =>
    have h : t.shape.run n = fun x => (t.run n x).map word := funext ih
    simp only [Shape.run, Tail.run, h, shape_round]

/-- Exchanging the arms without negating the test is another loop. -/
theorem swap_without_neg_unsound :
    ∃ (c : Test W) (t e : Shape W W), (Shape.ite c e t).run 2 3 ≠ (Shape.ite c t e).run 2 3 :=
  ⟨.cmp .lt id (fun _ => 1), .leave (fun _ => 7), .leave (fun _ => 9), by decide⟩

/-! ## 3. Inlining (`foldBind`, `foldCopy`) -/

/-- Pure expressions. A name is a number, as the compiler compares binders by identity. -/
inductive Ex where
  | lit (v : W)
  | var (n : Nat)
  | op (f : W → W → W) (a b : Ex)
  | ite (c a b : Ex)
  | bind (n : Nat) (a b : Ex)

def upd {A : Type} (r : Nat → A) (n : Nat) (v : A) : Nat → A := fun m => if m = n then v else r m

def Ex.eval : Ex → (Nat → W) → W
  | .lit v, _ => v
  | .var n, r => r n
  | .op f a b, r => f (a.eval r) (b.eval r)
  | .ite c a b, r => if c.eval r = 0 then b.eval r else a.eval r
  | .bind n a b, r => b.eval (upd r n (a.eval r))

def Ex.uses (n : Nat) : Ex → Prop
  | .lit _ => False
  | .var m => m = n
  | .op _ a b => a.uses n ∨ b.uses n
  | .ite c a b => c.uses n ∨ a.uses n ∨ b.uses n
  | .bind m a b => a.uses n ∨ m = n ∨ b.uses n

def Ex.subst (σ : Nat → Ex) : Ex → Ex
  | .lit v => .lit v
  | .var n => σ n
  | .op f a b => .op f (a.subst σ) (b.subst σ)
  | .ite c a b => .ite (c.subst σ) (a.subst σ) (b.subst σ)
  | .bind n a b => .bind n (a.subst σ) (b.subst (upd σ n (.var n)))

/-- No argument uses a name that the body binds: `foldCopy` gives every `let` a new node. -/
def Clean (σ : Nat → Ex) : Ex → Prop
  | .lit _ => True
  | .var _ => True
  | .op _ a b => Clean σ a ∧ Clean σ b
  | .ite c a b => Clean σ c ∧ Clean σ a ∧ Clean σ b
  | .bind n a b => Clean σ a ∧ (∀ m, m ≠ n → ¬(σ m).uses n) ∧ Clean (upd σ n (.var n)) b

theorem eval_unused (e : Ex) (n : Nat) (v : W) (r : Nat → W) (h : ¬e.uses n) :
    e.eval (upd r n v) = e.eval r := by
  induction e generalizing r with
  | lit _ => rfl
  | var m =>
    have : m ≠ n := h
    simp [Ex.eval, upd, this]
  | op f a b ha hb =>
    simp only [Ex.uses, not_or] at h
    simp [Ex.eval, ha r h.1, hb r h.2]
  | ite c a b hc ha hb =>
    simp only [Ex.uses, not_or] at h
    simp [Ex.eval, hc r h.1, ha r h.2.1, hb r h.2.2]
  | bind m a b ha hb =>
    simp only [Ex.uses, not_or] at h
    have hs : upd (upd r n v) m (a.eval r) = upd (upd r m (a.eval r)) n v := by
      funext k
      by_cases hk : k = m <;> by_cases hn : k = n <;> simp_all [upd]
    simp [Ex.eval, ha r h.1, hs, hb _ h.2.2]

/-- The inlined body has the value of the call. -/
theorem inline_sound (e : Ex) (σ : Nat → Ex) (r : Nat → W) (h : Clean σ e) :
    (e.subst σ).eval r = e.eval fun m => (σ m).eval r := by
  induction e generalizing σ r with
  | lit _ => rfl
  | var _ => rfl
  | op f a b ha hb => simp [Ex.subst, Ex.eval, ha σ r h.1, hb σ r h.2]
  | ite c a b hc ha hb => simp [Ex.subst, Ex.eval, hc σ r h.1, ha σ r h.2.1, hb σ r h.2.2]
  | bind n a b ha hb =>
    simp only [Ex.subst, Ex.eval, hb _ _ h.2.2, ha σ r h.1]
    congr 1
    funext m
    by_cases hm : m = n
    · simp [upd, hm, Ex.eval]
    · simp [upd, hm, eval_unused _ _ _ _ (h.2.1 m hm)]

/-- A `let` in front of the copy and its name in the parameter's place are as good as the argument
    itself, when no other argument uses that name. -/
theorem bind_argument (e a : Ex) (σ : Nat → Ex) (p t : Nat) (r : Nat → W)
    (hσ : ∀ m, m ≠ p → ¬(σ m).uses t) (h : Clean (upd σ p (.var t)) e) :
    (Ex.bind t a (e.subst (upd σ p (.var t)))).eval r =
      e.eval (upd (fun m => (σ m).eval r) p (a.eval r)) := by
  simp only [Ex.eval, inline_sound e _ _ h]
  congr 1
  funext m
  by_cases hm : m = p
  · simp [upd, hm, Ex.eval]
  · simp [upd, hm, eval_unused _ _ _ _ (hσ m hm)]

/-- Without new names the body's `let` captures the argument. -/
theorem capture_unsound :
    ((Ex.bind 1 (.lit 7) (.var 0)).subst fun _ => .var 1).eval (fun _ => 3) ≠
      (Ex.bind 1 (.lit 7) (.var 0)).eval fun _ => 3 := by decide

/-- An argument that reads memory may not move behind one that writes it, so `foldBind` keeps a `let`
    for each argument when one of them is not pure. -/
theorem read_past_write_unsound :
    ∃ (m : Nat → W) (i : Nat) (v : W), (upd m i v) i ≠ m i :=
  ⟨fun _ => 0, 0, 5, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let mut count : Nat := 0
  for (name, info) in (← Lean.getEnv).constants.map₂.toList do
    if let .thmInfo _ := info then
      count := count + 1
      for ax in ← Lean.collectAxioms name do
        unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
          throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopShape: no theorem uses a forbidden axiom ({count} checked, with generated ones)"

run_cmd auditAll

end Fire.LoopShape
