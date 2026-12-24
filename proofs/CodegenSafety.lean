import Lean

/-!
Model-level Lean 4 soundness theorems and negative counterexamples for the
Wave 1 compiler security & soundness fixes:

1. `ByteBuf.grow` capacity modeling on `Io.mapFile` buffers (`cap = 0 < len`).
2. ARM64 `FCMP` NZCV flag decoding for `Float.cmp(a, b) = 0` (`B.MI` vs `B.LT`).
3. `--lib` C-ABI canonical `bool` entry validation (`b <= 1` vs `b = 2`).

Zero `sorry`, zero `admit`, zero custom `axiom` declarations. Audited via
`Lean.collectAxioms` to depend only on `{propext, Classical.choice, Quot.sound}`.
-/

namespace Fire.CodegenSafety

set_option autoImplicit false
set_option warningAsError true

/-- Exact runtime capacity transition of `fire_os_buf_grow(b, req)`:
    when `req <= oldLen`, `b` is returned unchanged (preserving `oldCap`, which
    is `0` for `Io.mapFile` buffers). When `req > oldLen`, capacity grows to at
    least `req` (preserving `oldCap` if already `>= req`). -/
def runtimeGrowCap (oldLen oldCap req : Nat) : Nat :=
  if req ≤ oldLen then oldCap
  else if oldCap ≥ req then oldCap
  else req

/-- Fixed SMT capacity model matching `bootstrap/bytebuf.fire:smByteBufGrowTerm`. -/
def fixedSmtGrowCap (oldLen oldCap req : Nat) : Nat :=
  if req ≤ oldLen then oldCap
  else if oldCap ≥ req then oldCap
  else req

/-- Old (buggy) SMT capacity model: forced `newCap >= max req oldLen` even when
    `req <= oldLen`, contradicting `Io.mapFile` buffers (`oldCap = 0 < oldLen`). -/
def oldSmtGrowCap (oldLen oldCap req : Nat) : Nat :=
  let nl := max req oldLen
  if oldCap ≥ nl then oldCap else nl

theorem growCap_fixed_matches_runtime (oldLen oldCap req : Nat) :
    fixedSmtGrowCap oldLen oldCap req = runtimeGrowCap oldLen oldCap req := rfl

theorem growCap_fixed_preserves_mmap_zero (oldLen : Nat) (_h : oldLen > 0) :
    fixedSmtGrowCap oldLen 0 0 = 0 := by
  simp [fixedSmtGrowCap]

theorem old_growCap_unsound_on_mmap :
    ∃ (oldLen oldCap req : Nat),
      oldLen > 0 ∧ oldCap = 0 ∧
      oldSmtGrowCap oldLen oldCap req ≥ oldLen ∧
      runtimeGrowCap oldLen oldCap req < oldLen :=
  ⟨5, 0, 0, by decide, rfl, by decide, by decide⟩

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
    ``growCap_fixed_matches_runtime,
    ``growCap_fixed_preserves_mmap_zero,
    ``old_growCap_unsound_on_mmap,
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
