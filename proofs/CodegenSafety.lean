import Lean

/-!
Model-level Lean 4 soundness theorems and negative counterexamples for the
Wave 1 compiler security & soundness fixes:

1. What the proof model of a `ByteBuf` must depend on, and why it has no capacity.
2. ARM64 `FCMP` NZCV flag decoding for `Float.cmp(a, b) = 0` (`B.MI` vs `B.LT`).
3. `--lib` C-ABI canonical `bool` entry validation (`b <= 1` vs `b = 2`).

Zero `sorry`, zero `admit`, zero custom `axiom` declarations. Audited via
`Lean.collectAxioms` to depend only on `{propext, Classical.choice, Quot.sound}`.
-/

namespace Fire.CodegenSafety

set_option autoImplicit false
set_option warningAsError true

/-! ### The proof model of a `ByteBuf` (`bootstrap/bytebuf.fire`: `ZK`, `smBufMut`, `smBufCat`)

The solver sees a buffer as its length and one word that stands for its bytes. After a
write that word is `bbmut op old x y`, for an uninterpreted `bbmut`. This is sound if every
run has a reading of `bbmut` and `bbget` under which the terms have the values of the run.
It has one when the term is given everything that the new bytes depend on. -/

abbrev Bytes := List Nat

/-- `apply op old x y` is what the runtime leaves in the buffer. The run visits finitely
many buffers, so distinct ones can have distinct words (`hcode`). -/
theorem bufferTerm_sound {Op Word : Type} [Inhabited Word]
    (apply : Op → Bytes → Nat → Nat → Bytes) (code : Bytes → Word) (run : Bytes → Prop)
    (hcode : ∀ a b, run a → run b → code a = code b → a = b) :
    ∃ (bbmut : Op → Word → Nat → Nat → Word) (bbget : Word → Nat → Nat),
      (∀ op old x y, run old → bbmut op (code old) x y = code (apply op old x y)) ∧
      (∀ b i, run b → bbget (code b) i = b.getD i 0) := by
  classical
  refine ⟨fun op w x y => if h : ∃ b, run b ∧ code b = w then code (apply op h.choose x y) else default,
          fun w i => if h : ∃ b, run b ∧ code b = w then h.choose.getD i 0 else 0, ?_, ?_⟩
  · intro op old x y hr
    have h : ∃ b, run b ∧ code b = code old := ⟨old, hr, rfl⟩
    have e : h.choose = old := hcode _ _ h.choose_spec.1 hr h.choose_spec.2
    simp only [dite_eq_left h, e]
  · intro b i hr
    have h : ∃ c, run c ∧ code c = code b := ⟨b, hr, rfl⟩
    have e : h.choose = b := hcode _ _ h.choose_spec.1 hr h.choose_spec.2
    simp only [dite_eq_left h, e]

/-- 0.0.3.12: the term for `byteBufSet(b, i, v)` left out `v`. No reading of it is right for
a definition that stores its argument, so the solver could prove anything from two calls. -/
theorem setTerm_without_value_unsound {Word : Type} (code : Bytes → Word) :
    ¬ ∃ (bbmut : Word → Word) (bbget : Word → Nat → Nat),
      ∀ v, bbget (bbmut (code [0])) 0 = ([0].set 0 v).getD 0 0 := by
  rintro ⟨m, g, h⟩
  have h1 := h 1
  have h2 := h 2
  simp at h1 h2
  omega

/-- 0.0.3.12: `byteBuf(n)` and `byteBufFill(n, v)` had the same term. -/
theorem fillTerm_without_value_unsound :
    ¬ ∃ (term : Nat → Nat → Nat), ∀ n v i, i < n → term n i = (List.replicate n v).getD i 0 := by
  rintro ⟨t, h⟩
  have h1 := h 1 1 0 (by decide)
  have h2 := h 1 2 0 (by decide)
  simp at h1 h2
  omega

/-- `buf_alloc_fill` in `runtime/os.c`: a freed buffer is used again with its capacity. -/
def allocCap (pool : List Nat) (n : Nat) : Nat :=
  match pool with
  | [] => n
  | c :: _ => max c n

/-- So a capacity is no function of the program's values, and every `byteBufCap` is a new
unknown. 0.0.3.12 took it to be the length that was asked for. -/
theorem capacity_of_length_unsound : ¬ ∃ f : Nat → Nat, ∀ pool n, allocCap pool n = f n := by
  rintro ⟨f, h⟩
  have h1 := h [] 1
  have h2 := h [500] 1
  simp [allocCap] at h1 h2
  omega

/-- IEEE-754 comparison outcome. -/
inductive FcmpRel where
  | lt
  | eq
  | gt
  | unordered
  deriving DecidableEq, Repr

/-- `Float.cmp` result matching `runtime/float.c` and Z3's `f64_13`. -/
def floatCmpCode : FcmpRel → Nat
  | .lt        => 0
  | .eq        => 1
  | .gt        => 2
  | .unordered => 3

/-- AArch64 `FCMP` condition flags `(N, Z, C, V)`. -/
structure Nzcv where
  n : Bool
  z : Bool
  c : Bool
  v : Bool
  deriving DecidableEq, Repr

def fcmpFlags : FcmpRel → Nzcv
  | .lt        => ⟨true,  false, false, false⟩ -- 1000
  | .eq        => ⟨false, true,  true,  false⟩ -- 0110
  | .gt        => ⟨false, false, true,  false⟩ -- 0010
  | .unordered => ⟨false, false, true,  true⟩  -- 0011

/-- ARM64 `B.MI` (`cond = 4`): `N == 1`. -/
def condMI (f : Nzcv) : Bool := f.n

/-- ARM64 `B.LT` (`cond = 11`): `N != V`. -/
def condLT (f : Nzcv) : Bool := f.n != f.v

theorem condMI_iff_floatCmp_zero (r : FcmpRel) :
    condMI (fcmpFlags r) = true ↔ floatCmpCode r = 0 := by
  cases r <;> decide

theorem condLT_unsound_on_nan :
    condLT (fcmpFlags .unordered) = true ∧ floatCmpCode .unordered ≠ 0 := by
  decide

/-- `--lib` C-ABI boolean check matching `bootstrap/slice.fire`: `b <= 1`. -/
def isCanonicalBool (b : BitVec 64) : Bool := b ≤ 1#64

/-- Branch truth (`test rax, rax` / `cbnz`) on a raw 64-bit word. -/
def wordTruthy (b : BitVec 64) : Bool := b != 0#64

/-- Logical negation (`xor rax, 1`) on x86-64. -/
def x64Not (b : BitVec 64) : BitVec 64 := b ^^^ 1#64

theorem canonical_bool_exclusive_exhaustive (b : BitVec 64)
    (h : isCanonicalBool b = true) :
    wordTruthy b != wordTruthy (x64Not b) := by
  have hle : b.toNat ≤ 1 := by simpa [isCanonicalBool, BitVec.le_def] using h
  have hcases : b.toNat = 0 ∨ b.toNat = 1 := by omega
  rcases hcases with h0 | h1
  · have : b = 0#64 := BitVec.eq_of_toNat_eq h0
    subst this; decide
  · have : b = 1#64 := BitVec.eq_of_toNat_eq h1
    subst this; decide

theorem unvalidated_bool_both_true :
    ∃ (b : BitVec 64),
      isCanonicalBool b = false ∧
      wordTruthy b = true ∧
      wordTruthy (x64Not b) = true :=
  ⟨2#64, by decide, by decide, by decide⟩

/-! ## A bool as a word in a register (`aT`, `xlCmp` in `xloop.fire`) -/

/-- The one form of a bool in a register, a frame slot, an argument and a result. -/
def boolWord (b : Bool) : BitVec 64 := if b then 1#64 else 0#64

/-- One arm of a value-if writes 1, the other 0. That word passes the entry's test, decides a later
    `test r, r` as the bool does, and two of them are the same word exactly when the bools are equal. -/
theorem boolWord_sound (a b : Bool) :
    isCanonicalBool (boolWord a) = true ∧ wordTruthy (boolWord a) = a ∧
      (boolWord a = boolWord b ↔ a = b) ∧ x64Not (boolWord a) = boolWord (!a) := by
  cases a <;> cases b <;> decide

/-- A bool result of which only the low byte is defined (the C convention) is no `boolWord`: this
    false decides like true. Such a word may not enter a register loop as it is. -/
theorem lowByte_bool_unsound :
    ∃ w : BitVec 64, w.truncate 8 = (boolWord false).truncate 8 ∧ wordTruthy w = true ∧
      w ≠ boolWord false :=
  ⟨0x100#64, by decide, by decide, by decide⟩

/-- `a && b` as a value: a branch around the right side, which may stop the program (`none`). -/
def andBranch (a : Bool) (b : Option Bool) : Option (BitVec 64) :=
  if a then b.map boolWord else some (boolWord false)

/-- `a && b` with both sides computed first. -/
def andEager (a : Bool) (b : Option Bool) : Option (BitVec 64) :=
  b.map fun b => boolWord a &&& boolWord b

theorem andBranch_sound (a : Bool) (b : Option Bool) :
    andBranch a b = (if a then b else some false).map boolWord := by
  cases a <;> rfl

/-- With the right side first the program stops where the source does not. -/
theorem andEager_unsound : andEager false none ≠ andBranch false none := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``bufferTerm_sound,
    ``setTerm_without_value_unsound,
    ``fillTerm_without_value_unsound,
    ``capacity_of_length_unsound,
    ``condMI_iff_floatCmp_zero,
    ``condLT_unsound_on_nan,
    ``canonical_bool_exclusive_exhaustive,
    ``unvalidated_bool_both_true,
    ``boolWord_sound,
    ``lowByte_bool_unsound,
    ``andBranch_sound,
    ``andEager_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.CodegenSafety: audited {thms.length} theorems"

run_cmd auditAll

end Fire.CodegenSafety
