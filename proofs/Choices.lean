import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness theorems and negative counterexamples for choices without a jump in the
-- x86-64 register code of loops (bootstrap/xloop.fire: xlFlag, xlIfE with xlCt/xlCv, xlSatDec):
-- a comparison as a value of type `bool`, `if c then a else b` as CMOVcc, and `x - 1` that stays at 0.
--
-- Scope: the rules, not the text of xloop.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.Choices

/-! ### A comparison as a value: SETcc writes 8 of the 64 bits, MOVZX clears the others -/

def setcc (old : BitVec 64) (c : Bool) : BitVec 64 :=
  (old &&& 0xffffffffffffff00#64) ||| (if c then 1#64 else 0#64)

def movzx (r : BitVec 64) : BitVec 64 := r &&& 0xff#64

theorem flag_sound (old : BitVec 64) (c : Bool) : movzx (setcc old c) = if c then 1#64 else 0#64 := by
  unfold movzx setcc
  have h : 0xffffffffffffff00#64 &&& 0xff#64 = 0#64 := by decide
  rw [BitVec.and_or_distrib_right, BitVec.and_assoc, h]
  cases c <;> simp

/-- Without MOVZX the register keeps the old upper bits, and `false` is read as `true`. -/
theorem flag_without_movzx_unsound : ∃ old : BitVec 64, setcc old false ≠ 0#64 := ⟨0x100#64, by decide⟩

/-- `!b` of such a value is XOR with 1; the opposite of all its bits is not a `bool`. -/
theorem flag_not_sound (c : Bool) :
    (if c then 1#64 else 0#64) ^^^ 1#64 = if !c then 1#64 else 0#64 := by cases c <;> decide

theorem flag_not_as_complement_unsound : ∃ c : Bool, ~~~(if c then 1#64 else 0#64) ≠ if !c then 1#64 else 0#64 :=
  ⟨true, by decide⟩

/-! ### `if c then a else b` as CMOVcc

The registers are a function from their numbers to words. The code computes `b` in the register `l`
of the result and `a` in a free register `y`, then compares, then moves `y` to `l` if `c` holds. -/

abbrev Regs := Nat → BitVec 64

def write (s : Regs) (r : Nat) (v : BitVec 64) : Regs := fun p => if p = r then v else s p

/-- `f` reads none of the registers in `rs`. -/
def Avoids {α : Type} (f : Regs → α) (rs : List Nat) : Prop :=
  ∀ s t : Regs, (∀ p, p ∉ rs → s p = t p) → f s = f t

def select (l y : Nat) (c : Regs → Bool) (a b : Regs → BitVec 64) (s : Regs) : Regs :=
  let s1 := write s l (b s)
  let s2 := write s1 y (a s1)
  if c s2 then write s2 l (s2 y) else s2

/-- What the jumps would do: only the arm that is chosen is computed. -/
def branch (c : Regs → Bool) (a b : Regs → BitVec 64) (s : Regs) : BitVec 64 := if c s then a s else b s

theorem select_sound (l y : Nat) (c : Regs → Bool) (a b : Regs → BitVec 64) (s : Regs)
    (hy : y ≠ l) (ha : Avoids a [l]) (hc : Avoids c [l, y]) :
    select l y c a b s l = branch c a b s := by
  have e1 : a (write s l (b s)) = a s := ha _ _ (by intro p hp; simp at hp; simp [write, hp])
  have e2 : c (write (write s l (b s)) y (a s)) = c s :=
    hc _ _ (by intro p hp; simp at hp; simp [write, hp.1, hp.2])
  simp only [select, branch, e1, e2]
  cases c s <;> simp [write, hy.symm]

/-- No other register changes. -/
theorem select_keeps (l y : Nat) (c : Regs → Bool) (a b : Regs → BitVec 64) (s : Regs) (p : Nat)
    (hl : p ≠ l) (hy : p ≠ y) : select l y c a b s p = s p := by
  simp only [select]
  split <;> simp [write, hl, hy]

/-- A comparison that reads the register of the result sees the arm instead: `x := if x > 5 then 7 else 9`. -/
theorem select_in_place_unsound :
    ∃ (c : Regs → Bool) (a b : Regs → BitVec 64) (s : Regs),
      select 0 1 c a b s 0 ≠ branch c a b s := by
  refine ⟨fun s => decide (s 0 > 5#64), fun _ => 7, fun _ => 9, fun _ => 0, ?_⟩
  decide

/-- Memory next to the word: an arm that writes may not be computed when it is not chosen, so
    `xlCv` accepts only names, constants, comparisons and sums. -/
def selectM {M : Type} (c : Bool) (a b : M → M × BitVec 64) (m : M) : M × BitVec 64 :=
  let r := b m
  let q := a r.1
  (q.1, if c then q.2 else r.2)

def branchM {M : Type} (c : Bool) (a b : M → M × BitVec 64) (m : M) : M × BitVec 64 := if c then a m else b m

theorem select_pure_sound {M : Type} (c : Bool) (a b : M → M × BitVec 64) (m : M)
    (ha : ∀ n, (a n).1 = n) (hb : ∀ n, (b n).1 = n) : selectM c a b m = branchM c a b m := by
  have h1 := ha m
  have h2 := hb m
  cases c <;> simp [selectM, branchM, h1, h2] <;> rw [Prod.ext_iff] <;> simp [h1, h2]

theorem select_with_store_unsound :
    ∃ (a b : Nat → Nat × BitVec 64), selectM false a b 0 ≠ branchM false a b 0 :=
  ⟨fun _ => (1, 0), fun m => (m, 0), by decide⟩

/-! ### `if x = 0 then 0 else x - 1`: SUB sets the carry when it borrows, CMOVB then takes the old 0 back -/

def carryOfSub (x : BitVec 64) : Bool := x.ult 1#64
def zeroOfSub (x : BitVec 64) : Bool := x - 1#64 == 0#64

theorem decrement_sound (x : BitVec 64) :
    (if carryOfSub x then x else x - 1#64) = if x = 0#64 then 0#64 else x - 1#64 := by
  by_cases h : x = 0#64
  · subst h; decide
  · have n : x.toNat ≠ 0 := fun e => h (BitVec.eq_of_toNat_eq (by simpa using e))
    have b : carryOfSub x = false := by
      simp only [carryOfSub, BitVec.ult, BitVec.toNat_ofNat]
      simp only [decide_eq_false_iff_not]
      omega
    simp [b, h]

/-- The flags of a test in front of SUB are gone behind it. CMOVE then reads "is x - 1 zero", and 1
    stays 1: bench/miscompiled/decrement_not_below_zero.fire. -/
theorem decrement_with_zero_flag_unsound :
    ∃ x : BitVec 64, (if zeroOfSub x then x else x - 1#64) ≠ if x = 0#64 then 0#64 else x - 1#64 :=
  ⟨1#64, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``flag_sound, ``flag_without_movzx_unsound, ``flag_not_sound, ``flag_not_as_complement_unsound,
    ``select_sound, ``select_keeps, ``select_in_place_unsound, ``select_pure_sound, ``select_with_store_unsound,
    ``decrement_sound, ``decrement_with_zero_flag_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.Choices: audited {thms.length} theorems"

run_cmd auditAll

end Fire.Choices
