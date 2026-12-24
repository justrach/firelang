import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level Lean 4 soundness theorems and negative counterexamples for
-- Round 6 register-loop coalescing, x86-64 memory-operand imm8 compare fusion,
-- callee-saved homing + staged self-tail swaps, and ARM64 pinned-slice base-add CSE:
--   * bootstrap/loop.fire & bootstrap/xloop.fire (coalesced empty-else value-if)
--   * bootstrap/xloop.fire (memory-operand sign-extended imm8/imm32 compare fusion)
--   * bootstrap/frame.fire & bootstrap/xfunction.fire (disjoint monotone cell(211)
--     callee-saved homes, SysV xSaveCS vs outgoing stack-arg slots, staged
--     simultaneous self-tail swap)
--   * bootstrap/loop.fire (pinned-slice base-add CSE preservation across value-if
--     when cell(189) - 1 < r)
--   * both passes (a register is reused only when no later read lives in it, and
--     the saturating decrement of xloop.fire)
--
-- Scope: model-level proofs of the mathematical invariants and failure
-- counterexamples. They do NOT prove end-to-end machine-code refinement of
-- bootstrap/*.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopCoalesce

/-! ## 1. Coalesced Empty-Else Value-`if` (`loop.fire` & `xloop.fire`) -/

abbrev Reg := Nat
abbrev Var := Nat
abbrev RegFile := Reg → Nat

def writeReg (rf : RegFile) (r : Reg) (v : Nat) : RegFile :=
  fun k => if k == r then v else rf k

@[simp] theorem writeReg_self (rf : RegFile) (r : Reg) (v : Nat) :
    writeReg rf r v r = v := by
  simp [writeReg]

@[simp] theorem writeReg_ne (rf : RegFile) (r k : Reg) (v : Nat) (h : k ≠ r) :
    writeReg rf r v k = rf k := by
  have hne : (k == r) = false := beq_eq_false_iff_ne.mpr h
  simp [writeReg, hne]

/-- Straight-line prelude binding or guard step writing a single register. -/
structure RegStep where
  dst : Reg
  eval : RegFile → Nat

def runSteps (steps : List RegStep) (rf : RegFile) : RegFile :=
  steps.foldl (fun s st => writeReg s st.dst (st.eval s)) rf

/-- `r` is never written by any step in `steps`. -/
def RegReadOnly (r : Reg) (steps : List RegStep) : Prop :=
  ∀ st, st ∈ steps → st.dst ≠ r

/-- Read-only registers remain unchanged after executing `steps`. -/
theorem runSteps_preserves_ro (steps : List RegStep) (rf : RegFile) (r : Reg)
    (hro : RegReadOnly r steps) :
    runSteps steps rf r = rf r := by
  induction steps generalizing rf with
  | nil => rfl
  | cons st rest ih =>
    simp only [runSteps, List.foldl_cons]
    have hdst : st.dst ≠ r := hro st (by simp)
    have hrest : RegReadOnly r rest := fun s hs => hro s (by simp [hs])
    have := ih (writeReg rf st.dst (st.eval rf)) hrest
    simpa [runSteps, writeReg_ne rf st.dst r (st.eval rf) (Ne.symm hdst)] using this

/-- Uncoalesced empty-else value-`if` (`let y := if cond then (prelude; d) else v`)
    writing the result into `dst`, keeping `rv` (the register holding `v`) separate. -/
def evalValIfUnCoalesced (condSteps : List RegStep) (cond : RegFile → Bool)
    (prelude : List RegStep) (armVal : RegFile → Nat)
    (rv dst : Reg) (rf : RegFile) : RegFile :=
  let rfC := runSteps condSteps rf
  if cond rfC then
    let rfP := runSteps prelude rfC
    writeReg rfP dst (armVal rfP)
  else
    writeReg rfC dst (rfC rv)

/-- Coalesced empty-else value-`if` targeting `dst := rv`, eliding the trailing
    `jmp L_end` and the empty `else` move `mov rv, rv`. -/
def evalValIfCoalesced (condSteps : List RegStep) (cond : RegFile → Bool)
    (prelude : List RegStep) (armVal : RegFile → Nat)
    (rv : Reg) (rf : RegFile) : RegFile :=
  let rfC := runSteps condSteps rf
  if cond rfC then
    let rfP := runSteps prelude rfC
    writeReg rfP rv (armVal rfP)
  else
    rfC

/-- Observable continuation model for `let y := ... in body`. -/
structure ContSpec where
  freeVars : List Var
  eval : (Var → Nat) → Nat

/-- Soundness 1a: coalescing `let y := if cond then (prelude; d) else v; body`
    into `rv` (without overwriting `cell(vn+3)` or allocating a fresh register)
    produces the exact same continuation result and live register bindings when:
      1. `v` is NOT free in `body`,
      2. `rv` is read-only across `condSteps` and `prelude`, and
      3. no other live variable `w` in `body` (or in `et`) resides in `rv`. -/
theorem coalesceEmptyElse_sound
    (condSteps : List RegStep) (cond : RegFile → Bool)
    (prelude : List RegStep) (armVal : RegFile → Nat)
    (env : Var → Reg) (v y : Var) (rv dst : Reg) (body : ContSpec) (rf : RegFile)
    (hvDead : v ∉ body.freeVars)
    (hroC : RegReadOnly rv condSteps)
    (hroP : RegReadOnly rv prelude)
    (hnoAlias : ∀ w, w ∈ body.freeVars → w ≠ y → w ≠ v → env w ≠ rv ∧ env w ≠ dst)
    (hcontCongr : ∀ ρ₁ ρ₂ : Var → Nat, (∀ w, w ∈ body.freeVars → ρ₁ w = ρ₂ w) →
      body.eval ρ₁ = body.eval ρ₂) :
    let rfRef  := evalValIfUnCoalesced condSteps cond prelude armVal rv dst rf
    let rfCoal := evalValIfCoalesced condSteps cond prelude armVal rv rf
    let ρRef   := fun w => if w == y then rfRef dst else rfRef (env w)
    let ρCoal  := fun w => if w == y then rfCoal rv else rfCoal (env w)
    (rfCoal rv = rfRef dst) ∧
    (∀ r, r ≠ rv → r ≠ dst → rfCoal r = rfRef r) ∧
    (runSteps prelude (runSteps condSteps rf) rv = rf rv) ∧
    body.eval ρCoal = body.eval ρRef := by
  dsimp only
  have hro : runSteps prelude (runSteps condSteps rf) rv = rf rv := by
    rw [runSteps_preserves_ro prelude (runSteps condSteps rf) rv hroP]
    exact runSteps_preserves_ro condSteps rf rv hroC
  have hres : evalValIfCoalesced condSteps cond prelude armVal rv rf rv =
              evalValIfUnCoalesced condSteps cond prelude armVal rv dst rf dst := by
    unfold evalValIfCoalesced evalValIfUnCoalesced
    by_cases hc : cond (runSteps condSteps rf) = true <;> simp [hc]
  have hother : ∀ r, r ≠ rv → r ≠ dst →
      evalValIfCoalesced condSteps cond prelude armVal rv rf r =
      evalValIfUnCoalesced condSteps cond prelude armVal rv dst rf r := by
    intro r hrv hdst
    unfold evalValIfCoalesced evalValIfUnCoalesced
    by_cases hc : cond (runSteps condSteps rf) = true
    · simp only [hc, ↓reduceIte]
      rw [writeReg_ne _ rv r _ hrv, writeReg_ne _ dst r _ hdst]
    · simp only [hc, Bool.false_eq_true, ↓reduceIte]
      rw [writeReg_ne _ dst r _ hdst]
  refine ⟨hres, hother, hro, ?_⟩
  apply hcontCongr
  intro w hw
  by_cases hwy : w = y
  · subst hwy
    simp [hres]
  · have hneq : (w == y) = false := beq_eq_false_iff_ne.mpr hwy
    have hwv : w ≠ v := fun heq => hvDead (heq ▸ hw)
    obtain ⟨hneRv, hneDst⟩ := hnoAlias w hw hwy hwv
    simp only [hneq, Bool.false_eq_true, ↓reduceIte]
    exact hother (env w) hneRv hneDst

/-- Soundness 1b: read-only invariant also guarantees the arm prelude observes
    the original `rf rv` (untouched by `condSteps` and `prelude`), matching
    uncoalesced execution on both `true` and `false` branches. -/
theorem coalesceEmptyElse_armObservesOrig
    (condSteps : List RegStep) (prelude : List RegStep)
    (rv : Reg) (rf : RegFile)
    (hroC : RegReadOnly rv condSteps)
    (hroP : RegReadOnly rv prelude) :
    runSteps prelude (runSteps condSteps rf) rv = rf rv := by
  rw [runSteps_preserves_ro prelude (runSteps condSteps rf) rv hroP]
  exact runSteps_preserves_ro condSteps rf rv hroC

/-- Soundness 1c: chained coalescing of `t1 -> t2 -> t3` (as in `bfsSmallLoop`)
    into a single register `rv` matches three separate uncoalesced `let`s
    whenever each step's guard and prelude leave `rv` read-only and only the
    latest binding is live at each stage. -/
theorem coalesceChain3_sound
    (c1 c2 c3 : RegFile → Bool)
    (v1 v2 v3 : RegFile → Nat)
    (rv d1 d2 d3 : Reg) (rf : RegFile)
    (hc2 : ∀ s1 s2, (∀ r, r ≠ rv → r ≠ d1 → s1 r = s2 r) → s1 rv = s2 d1 →
      c2 s1 = c2 s2 ∧ v2 s1 = v2 s2)
    (hc3 : ∀ s1 s2, (∀ r, r ≠ rv → r ≠ d1 → r ≠ d2 → s1 r = s2 r) → s1 rv = s2 d2 →
      c3 s1 = c3 s2 ∧ v3 s1 = v3 s2) :
    let stepU := fun (c : RegFile → Bool) (v : RegFile → Nat) (src dst : Reg) (s : RegFile) =>
      if c s then writeReg s dst (v s) else writeReg s dst (s src)
    let stepC := fun (c : RegFile → Bool) (v : RegFile → Nat) (s : RegFile) =>
      if c s then writeReg s rv (v s) else s
    let ref := stepU c3 v3 d2 d3 (stepU c2 v2 d1 d2 (stepU c1 v1 rv d1 rf))
    let opt := stepC c3 v3 (stepC c2 v2 (stepC c1 v1 rf))
    opt rv = ref d3 := by
  dsimp only
  have hS1_eq :
      (if c1 rf then writeReg rf rv (v1 rf) else rf) rv =
      (if c1 rf then writeReg rf d1 (v1 rf) else writeReg rf d1 (rf rv)) d1 := by
    by_cases h : c1 rf = true <;> simp [h]
  have hS1_rest : ∀ r, r ≠ rv → r ≠ d1 →
      (if c1 rf then writeReg rf rv (v1 rf) else rf) r =
      (if c1 rf then writeReg rf d1 (v1 rf) else writeReg rf d1 (rf rv)) r := by
    intro r hr hd
    by_cases h : c1 rf = true <;> simp [h, hr, hd]
  let o1 := if c1 rf then writeReg rf rv (v1 rf) else rf
  let u1 := if c1 rf then writeReg rf d1 (v1 rf) else writeReg rf d1 (rf rv)
  obtain ⟨hcond2, hval2⟩ := hc2 o1 u1 hS1_rest hS1_eq
  have hS2_eq :
      (if c2 o1 then writeReg o1 rv (v2 o1) else o1) rv =
      (if c2 u1 then writeReg u1 d2 (v2 u1) else writeReg u1 d2 (u1 d1)) d2 := by
    rw [hcond2, hval2]
    by_cases h : c2 u1 = true
    · simp [h]
    · simp only [h, Bool.false_eq_true, ↓reduceIte, writeReg_self]
      exact hS1_eq
  have hS2_rest : ∀ r, r ≠ rv → r ≠ d1 → r ≠ d2 →
      (if c2 o1 then writeReg o1 rv (v2 o1) else o1) r =
      (if c2 u1 then writeReg u1 d2 (v2 u1) else writeReg u1 d2 (u1 d1)) r := by
    intro r hr hd1 hd2
    rw [hcond2]
    by_cases h : c2 u1 = true
    · simp only [h, ↓reduceIte]
      rw [writeReg_ne o1 rv r _ hr, writeReg_ne u1 d2 r _ hd2]
      exact hS1_rest r hr hd1
    · simp only [h, Bool.false_eq_true, ↓reduceIte]
      rw [writeReg_ne u1 d2 r _ hd2]
      exact hS1_rest r hr hd1
  let o2 := if c2 o1 then writeReg o1 rv (v2 o1) else o1
  let u2 := if c2 u1 then writeReg u1 d2 (v2 u1) else writeReg u1 d2 (u1 d1)
  obtain ⟨hcond3, hval3⟩ := hc3 o2 u2 hS2_rest hS2_eq
  show (if c3 o2 then writeReg o2 rv (v3 o2) else o2) rv =
       (if c3 u2 then writeReg u2 d3 (v3 u2) else writeReg u2 d3 (u2 d2)) d3
  rw [hcond3, hval3]
  by_cases h : c3 u2 = true
  · simp [h]
  · simp only [h, Bool.false_eq_true, ↓reduceIte, writeReg_self]
    exact hS2_eq

/-- Negative Counterexample 1a (`v ∈ freeVars(body)`): coalescing
    `let y := if true then 99 else v; y + v` into `r_v` overwrites live sibling
    `v = 7` with `99`, returning `198` instead of `106`. -/
theorem coalesce_liveSibling_unsound :
    let rv : Reg := 7
    let dst : Reg := 8
    let rf : RegFile := writeReg (fun _ => 0) rv 7
    let rfRef  := evalValIfUnCoalesced [] (fun _ => true) [] (fun _ => 99) rv dst rf
    let rfCoal := evalValIfCoalesced [] (fun _ => true) [] (fun _ => 99) rv rf
    let spec := rfRef dst + rfRef rv
    let bad  := rfCoal rv + rfCoal rv
    spec = 106 ∧ bad = 198 ∧ bad ≠ spec := by
  decide

/-- Negative Counterexample 1b (prelude clobber of `r_v`): when the `then`
    arm prelude overwrites `r_v` with `50` before `armVal` reads `v` (initially
    `7`), the arm computes `50 + 50 = 100` instead of `50 + 7 = 57`. -/
theorem coalesce_preludeClobber_unsound :
    let rv : Reg := 7
    let dst : Reg := 8
    let rf : RegFile := writeReg (fun _ => 0) rv 7
    let clobberPrelude : List RegStep := [{ dst := rv, eval := fun _ => 50 }]
    let armVal : RegFile → Nat := fun s => s rv + 50
    let rfRef := evalValIfUnCoalesced [] (fun _ => true) [{ dst := dst, eval := fun _ => 50 }]
                   (fun s => s rv + s dst) rv dst rf
    let rfBad := evalValIfCoalesced [] (fun _ => true) clobberPrelude armVal rv rf
    ¬ RegReadOnly rv clobberPrelude ∧
    rfRef dst = 57 ∧ rfBad rv = 100 ∧ rfBad rv ≠ rfRef dst := by
  refine ⟨?_, ?_, ?_, ?_⟩
  · intro h
    exact h { dst := 7, eval := fun _ => 50 } (by simp) rfl
  · decide
  · decide
  · decide

/-! ## 2. x86-64 Memory-Operand Sign-Extended `imm8`/`imm32` Compare Fusion -/

def sext8To64 (b : BitVec 8) : BitVec 64 := b.signExtend 64
def sext32To64 (w : BitVec 32) : BitVec 64 := w.signExtend 64
def trunc8 (x : BitVec 64) : BitVec 8 := x.truncate 8
def trunc32 (x : BitVec 64) : BitVec 32 := x.truncate 32

/-- Exact `xloop.fire` guard for `REX.W + 0x83 /7 ib` (`cmpq imm8, [mem]`):
    `imm64 ∈ [0, 127] ∪ [2^64 - 128, 2^64 - 1]`. -/
def fitsSextImm8 (imm : BitVec 64) : Bool :=
  imm.toNat < 128 || imm.toNat ≥ 18446744073709551488

/-- Exact `xloop.fire` guard for `REX.W + 0x81 /7 id` (`cmpq imm32, [mem]`):
    `imm64 ∈ [0, 2^31 - 1] ∪ [2^64 - 2^31, 2^64 - 1]`. -/
def fitsSextImm32 (imm : BitVec 64) : Bool :=
  imm.toNat < 2147483648 || imm.toNat ≥ 18446744071562067968

/-- Unsigned comparison codes matching `bootstrap/xloop.fire` opcodes `15..20`. -/
inductive CmpOp where
  | eq  -- 15: =
  | ne  -- 16: !=
  | lt  -- 17: <
  | le  -- 18: <=
  | gt  -- 19: >
  | ge  -- 20: >=
  deriving DecidableEq

def CmpOp.code : CmpOp → Nat
  | .eq => 15
  | .ne => 16
  | .lt => 17
  | .le => 18
  | .gt => 19
  | .ge => 20

/-- Exact operand-swap matching `if g < 17 then g else if g < 19 then g + 2 else g - 2`
    (swaps `17 <-> 19` and `18 <-> 20`, leaving `15` and `16` fixed). -/
def CmpOp.swap : CmpOp → CmpOp
  | .eq => .eq
  | .ne => .ne
  | .lt => .gt
  | .le => .ge
  | .gt => .lt
  | .ge => .le

theorem swap_matches_formula (op : CmpOp) :
    op.swap.code = (if op.code < 17 then op.code else if op.code < 19 then op.code + 2 else op.code - 2) := by
  cases op <;> decide

def evalCmp (op : CmpOp) (lhs rhs : BitVec 64) : Bool :=
  match op with
  | .eq => lhs == rhs
  | .ne => lhs != rhs
  | .lt => lhs.ult rhs
  | .le => lhs.ule rhs
  | .gt => rhs.ult lhs
  | .ge => rhs.ule lhs

/-- Negative counterexample catching the `37 - g` negation-vs-flip bug in
    `bootstrap/xloop.fire:95`: at `g = 17` (`<`), `37 - 17 = 20` (`>=`), which
    falsely returns `true` when `lhs = rhs = 5`. -/
theorem cmp_37subG_not_swap_unsound :
    let buggySwapCode := 37 - CmpOp.lt.code
    buggySwapCode = CmpOp.ge.code ∧
    evalCmp .ge 5#64 5#64 = true ∧
    evalCmp .lt 5#64 5#64 = false ∧
    evalCmp .ge 5#64 5#64 ≠ evalCmp .lt 5#64 5#64 := by
  decide

theorem sext8_roundtrip_iff (imm : BitVec 64) :
    sext8To64 (trunc8 imm) = imm ↔ fitsSextImm8 imm = true := by
  have hlt64 : imm.toNat < 18446744073709551616 := imm.isLt
  have hEq : sext8To64 (trunc8 imm) = imm ↔
      (if imm.toNat % 256 < 128 then imm.toNat % 256
       else 18446744073709551360 + imm.toNat % 256) = imm.toNat := by
    unfold sext8To64 trunc8
    rw [BitVec.toNat_eq]
    simp only [BitVec.signExtend, BitVec.toNat_ofInt]
    have hmod : (imm.truncate 8).toNat = imm.toNat % 256 := by
      simp [BitVec.truncate, BitVec.toNat_setWidth]
    have htoInt : (imm.truncate 8).toInt =
        if imm.toNat % 256 < 128 then ((imm.toNat % 256 : Nat) : Int)
        else ((imm.toNat % 256 : Nat) : Int) - 256 := by
      rw [BitVec.toInt_eq_toNat_cond, hmod]
      have h1 : (2 ^ 8 : Nat) = 256 := by decide
      rw [h1]
      split <;> split <;> omega
    have h2 : (2 ^ 64 : Int) = 18446744073709551616 := by decide
    simp only [BitVec.truncate] at htoInt
    rw [htoInt]
    change (((if imm.toNat % 256 < 128 then ((imm.toNat % 256 : Nat) : Int)
              else ((imm.toNat % 256 : Nat) : Int) - 256) % (2 ^ 64 : Int)).toNat = imm.toNat) ↔ _
    rw [h2]
    split <;> omega
  rw [hEq]
  unfold fitsSextImm8
  simp only [Bool.or_eq_true, decide_eq_true_eq]
  split <;> omega

theorem sext8_roundtrip_of_fits (imm : BitVec 64) (h : fitsSextImm8 imm = true) :
    sext8To64 (trunc8 imm) = imm :=
  (sext8_roundtrip_iff imm).mpr h

theorem sext32_roundtrip_iff (imm : BitVec 64) :
    sext32To64 (trunc32 imm) = imm ↔ fitsSextImm32 imm = true := by
  have hlt64 : imm.toNat < 18446744073709551616 := imm.isLt
  have hEq : sext32To64 (trunc32 imm) = imm ↔
      (if imm.toNat % 4294967296 < 2147483648 then imm.toNat % 4294967296
       else 18446744069414584320 + imm.toNat % 4294967296) = imm.toNat := by
    unfold sext32To64 trunc32
    rw [BitVec.toNat_eq]
    simp only [BitVec.signExtend, BitVec.toNat_ofInt]
    have hmod : (imm.truncate 32).toNat = imm.toNat % 4294967296 := by
      simp [BitVec.truncate, BitVec.toNat_setWidth]
    have htoInt : (imm.truncate 32).toInt =
        if imm.toNat % 4294967296 < 2147483648 then ((imm.toNat % 4294967296 : Nat) : Int)
        else ((imm.toNat % 4294967296 : Nat) : Int) - 4294967296 := by
      rw [BitVec.toInt_eq_toNat_cond, hmod]
      have h1 : (2 ^ 32 : Nat) = 4294967296 := by decide
      rw [h1]
      split <;> split <;> omega
    have h2 : (2 ^ 64 : Int) = 18446744073709551616 := by decide
    simp only [BitVec.truncate] at htoInt
    rw [htoInt]
    change (((if imm.toNat % 4294967296 < 2147483648 then ((imm.toNat % 4294967296 : Nat) : Int)
              else ((imm.toNat % 4294967296 : Nat) : Int) - 4294967296) % (2 ^ 64 : Int)).toNat = imm.toNat) ↔ _
    rw [h2]
    split <;> omega
  rw [hEq]
  unfold fitsSextImm32
  simp only [Bool.or_eq_true, decide_eq_true_eq]
  split <;> omega

theorem sext32_roundtrip_of_fits (imm : BitVec 64) (h : fitsSextImm32 imm = true) :
    sext32To64 (trunc32 imm) = imm :=
  (sext32_roundtrip_iff imm).mpr h

/-- Soundness 2a: `cmpq $imm8, [mem]` produces the exact same flag result as
    `movq [mem], %tmp; cmpq $imm64, %tmp` for all 6 unsigned relations whenever
    `imm64 ∈ [0, 127] ∪ [2^64 - 128, 2^64 - 1]`. -/
theorem memCmpImm8_sound (op : CmpOp) (memVal imm : BitVec 64)
    (hfits : fitsSextImm8 imm = true) :
    evalCmp op memVal (sext8To64 (trunc8 imm)) = evalCmp op memVal imm := by
  rw [sext8_roundtrip_of_fits imm hfits]

/-- Soundness 2b: symmetric `cmpq $imm8, [mem]` for `imm64 <op> [mem]` using
    `swapRel(op)` (`if g < 17 then g else if g < 19 then g + 2 else g - 2`). -/
theorem memCmpImm8_symmetric_sound (op : CmpOp) (memVal imm : BitVec 64)
    (hfits : fitsSextImm8 imm = true) :
    evalCmp op.swap memVal (sext8To64 (trunc8 imm)) = evalCmp op imm memVal := by
  rw [sext8_roundtrip_of_fits imm hfits]
  cases op <;> simp only [CmpOp.swap, evalCmp, BitVec.ult, BitVec.ule]
  · by_cases h : memVal = imm
    · subst h; simp
    · simp [beq_eq_false_iff_ne.mpr h, beq_eq_false_iff_ne.mpr (Ne.symm h)]
  · by_cases h : memVal = imm
    · subst h; simp [bne]
    · simp [bne, beq_eq_false_iff_ne.mpr h, beq_eq_false_iff_ne.mpr (Ne.symm h)]

/-- Soundness 2c: `cmpq $imm32, [mem]` soundness for `[0, 2^31-1] ∪ [2^64-2^31, 2^64-1]`. -/
theorem memCmpImm32_sound (op : CmpOp) (memVal imm : BitVec 64)
    (hfits : fitsSextImm32 imm = true) :
    evalCmp op memVal (sext32To64 (trunc32 imm)) = evalCmp op memVal imm := by
  rw [sext32_roundtrip_of_fits imm hfits]

/-- Soundness 2d: boundary verification on `0`, `127`, `UINT64_MAX`, `UINT64_MAX - 127`. -/
theorem memCmpImm8_boundaries_ok :
    fitsSextImm8 0#64 = true ∧
    fitsSextImm8 127#64 = true ∧
    fitsSextImm8 0xFFFFFFFFFFFFFFFF#64 = true ∧
    fitsSextImm8 0xFFFFFFFFFFFFFF80#64 = true ∧
    fitsSextImm8 128#64 = false ∧
    fitsSextImm8 0xFFFFFFFFFFFFFF7F#64 = false := by
  decide

/-- Negative Counterexample 2: encoding `imm64 = 128` as a sign-extended `imm8`
    yields `0xFFFFFFFFFFFFFF80` (`2^64 - 128`), flipping both `=` at `128` and
    unsigned `<` at `200`. -/
theorem memCmpImm8_128_unsound :
    let imm : BitVec 64 := 128#64
    let encoded : BitVec 64 := sext8To64 (trunc8 imm)
    fitsSextImm8 imm = false ∧
    encoded = 0xFFFFFFFFFFFFFF80#64 ∧
    evalCmp .eq 128#64 imm = true ∧
    evalCmp .eq 128#64 encoded = false ∧
    evalCmp .lt 200#64 imm = false ∧
    evalCmp .lt 200#64 encoded = true := by
  decide

/-! ## 3. Disjoint Monotone `cell(211)` Callee-Saved Homes & Staged Self-Tail Swap -/

/-- SysV x86-64 callee-saved home register mapping for `cell(211) ∈ {0, 1, 2, 3}`:
    `0 -> %rbx (3)`, `1 -> %r12 (12)`, `2 -> %r13 (13)`, `3 -> %r14 (14)`. -/
def sysvCSReg : Fin 4 → Nat
  | ⟨0, _⟩ => 3
  | ⟨1, _⟩ => 12
  | ⟨2, _⟩ => 13
  | ⟨3, _⟩ => 14

theorem sysvCSReg_injective (i j : Fin 4) (h : sysvCSReg i = sysvCSReg j) : i = j := by
  revert i j h
  decide

/-- Encoded home token `16384 + reg` assigned by `cgRegParams` and `cgPlan`. -/
def sysvHomeToken (k : Fin 4) : Nat := 16384 + sysvCSReg k

/-- Sequential allocation of `pCount` parameter homes followed by `lCount`
    `let` homes using a single monotone counter `cell(211)`. -/
def allocHomes (start count : Nat) (h : start + count ≤ 4) : List (Fin 4) :=
  (List.finRange count).map (fun i => ⟨start + i.val, by omega⟩)

/-- Soundness 3a: every parameter home and every `let` home allocated from the
    shared monotone counter `cell(211)` is strictly disjoint (no aliasing). -/
theorem monotone_cs_homes_disjoint (pCount lCount : Nat)
    (hfit : pCount + lCount ≤ 4)
    (i : Fin pCount) (j : Fin lCount) :
    let pi : Fin 4 := ⟨i.val, by omega⟩
    let lj : Fin 4 := ⟨pCount + j.val, by omega⟩
    sysvHomeToken pi ≠ sysvHomeToken lj := by
  dsimp only [sysvHomeToken]
  intro heq
  have hreg : sysvCSReg ⟨i.val, by omega⟩ = sysvCSReg ⟨pCount + j.val, by omega⟩ := by omega
  have hidx := sysvCSReg_injective _ _ hreg
  have hval : i.val = pCount + j.val := congrArg Fin.val hidx
  omega

/-- SysV outgoing stack-argument byte offset `xAOf(i) = (i - 6) * 8`
    for argument index `i ≥ 6`. -/
def sysvArgOffset (i : Nat) : Nat := (i - 6) * 8

/-- SysV `xSaveCS` stack slots at `24, 32, 40, 48(%rsp)`. -/
def sysvSaveCSSlots : List Nat := [24, 32, 40, 48]

/-- Soundness 3b: when a function makes calls with at most `9` arguments
    (`i ∈ [6, 8]`, `cell(206) ≤ 24`), every outgoing stack-arg slot is strictly
    disjoint from every saved callee-saved register slot in `xSaveCS`. -/
theorem sysv_saveCS_disjoint_outgoingArgs (i slot : Nat)
    (hiLo : 6 ≤ i) (hiHi : i ≤ 8) (hs : slot ∈ sysvSaveCSSlots) :
    sysvArgOffset i + 8 ≤ slot := by
  have hlo : 24 ≤ slot := by
    simp only [sysvSaveCSSlots, List.mem_cons, List.not_mem_nil, or_false] at hs
    omega
  simp only [sysvArgOffset]
  omega

/-- Negative Counterexample 3a: a 10-arg SysV call (`i = 9`) writes argument 10
    to `xAOf(9) = 24(%rsp)`, directly clobbering saved `%rbx` at `24(%rsp)`. -/
theorem sysv_saveCS_arg10_overlap_unsound :
    sysvArgOffset 9 = 24 ∧ 24 ∈ sysvSaveCSSlots := by
  decide

/-- Exact 2-arg staged simultaneous self-tail swap `(h0, h1) := (h1, h0)`
    using disjoint staging slots `(s0, s1)`. -/
def stagedSwap2 (h0 h1 s0 s1 : Reg) (rf : RegFile) : RegFile :=
  let t0 := rf h1
  let t1 := rf h0
  let r1 := writeReg rf s0 t0
  let r2 := writeReg r1 s1 t1
  let r3 := writeReg r2 h0 (r2 s0)
  writeReg r3 h1 (r3 s1)

/-- Soundness 3c: staged simultaneous self-tail swap preserves parallel swap
    semantics `(rf' h0, rf' h1) = (rf h1, rf h0)` for all distinct homes and
    staging slots. -/
theorem stagedSelfTailSwap2_sound (h0 h1 s0 s1 : Reg) (rf : RegFile)
    (hh : h0 ≠ h1) (hs : s0 ≠ s1)
    (h0s1 : h0 ≠ s1) :
    let rf' := stagedSwap2 h0 h1 s0 s1 rf
    rf' h0 = rf h1 ∧ rf' h1 = rf h0 := by
  dsimp only [stagedSwap2]
  have h1s1_ne : s1 ≠ h0 := Ne.symm h0s1
  constructor
  · rw [writeReg_ne _ h1 h0 _ hh, writeReg_self]
    rw [writeReg_ne _ s1 s0 _ hs, writeReg_self]
  · rw [writeReg_self, writeReg_ne _ h0 s1 _ h1s1_ne, writeReg_self]

/-- Unstaged sequential self-tail update `h0 := h1; h1 := h0`. -/
def unstagedSwap2 (h0 h1 : Reg) (rf : RegFile) : RegFile :=
  let r1 := writeReg rf h0 (rf h1)
  writeReg r1 h1 (r1 h0)

/-- Negative Counterexample 3b: unstaged sequential self-tail swap corrupts
    `(10, 20)` into `(20, 20)` instead of `(20, 10)`. -/
theorem unstagedSelfTailSwap2_cycle_unsound :
    let rf := writeReg (writeReg (fun _ => 0) 3 10) 12 20
    let bad := unstagedSwap2 3 12 rf
    bad 3 = 20 ∧ bad 12 = 20 ∧ bad 12 ≠ rf 3 := by
  decide

/-- Negative Counterexample 3c: aliasing a `let` home with a live parameter's
    callee-saved home (`sysvCSReg 0 = %rbx`) destroys the parameter value. -/
theorem aliasedHome_clobber_unsound :
    let pHome := sysvCSReg ⟨0, by decide⟩
    let rf := writeReg (fun _ => 0) pHome 42
    let rfBad := writeReg rf pHome 999
    rf pHome = 42 ∧ rfBad pHome = 999 ∧ rfBad pHome ≠ rf pHome := by
  decide

/-! ## 4. Pinned-Slice Base-Add CSE Preservation Across Value-`if` (`loop.fire`) -/

/-- Model of ARM64 base-add CSE state: `some (g, h, d)` means register `d`
    (`cell(184)`) caches `rf g + rf h`, matching `cell(188)=g+1, cell(189)=h+1`. -/
structure CseState where
  entry : Option (Reg × Reg × Reg)

def CseValid (st : CseState) (rf : RegFile) : Prop :=
  match st.entry with
  | none => True
  | some (g, h, d) => rf d = rf g + rf h

/-- Invalidates `cell(188)` whenever a `let` writes to `h = cell(189) - 1`
    (or directly writes to `g` or `d`). -/
def cseOnWrite (st : CseState) (dst : Reg) : CseState :=
  match st.entry with
  | none => st
  | some (g, h, d) =>
    if dst == h || dst == g || dst == d then { entry := none } else st

/-- Executes a value-`if` arm using monotone scratch cursor `r`: every write
    targets a register `st.dst ≥ r` and never touches pinned slice register `g`
    or reserved CSE register `d`. -/
def ScratchBounded (r g d : Reg) (steps : List RegStep) : Prop :=
  ∀ st, st ∈ steps → st.dst ≥ r ∧ st.dst ≠ g ∧ st.dst ≠ d

/-- Soundness 4a: when `h < r`, pinned slice register `g` and reserved CSE
    register `d` are disjoint from arm writes, and both `then`/`else` arms only
    write scratch registers `≥ r`, the cached base-add `rf d = rf g + rf h` is
    preserved unconditionally across the entire value-`if` join. -/
theorem baseAddCse_preserve_across_if_sound
    (g h d r : Reg) (cond : Bool)
    (thenSteps elseSteps : List RegStep) (rf : RegFile)
    (hValid : CseValid { entry := some (g, h, d) } rf)
    (hLt : h < r)
    (hThen : ScratchBounded r g d thenSteps)
    (hElse : ScratchBounded r g d elseSteps) :
    let rfAfter := runSteps (if cond then thenSteps else elseSteps) rf
    CseValid { entry := some (g, h, d) } rfAfter := by
  dsimp only [CseValid] at hValid ⊢
  have hBound : ScratchBounded r g d (if cond then thenSteps else elseSteps) := by
    cases cond <;> assumption
  have hroH : RegReadOnly h (if cond then thenSteps else elseSteps) := by
    intro st hs
    have hge := (hBound st hs).1
    exact Nat.ne_of_gt (Nat.lt_of_lt_of_le hLt hge)
  have hroG : RegReadOnly g (if cond then thenSteps else elseSteps) :=
    fun st hs => (hBound st hs).2.1
  have hroD : RegReadOnly d (if cond then thenSteps else elseSteps) :=
    fun st hs => (hBound st hs).2.2
  rw [runSteps_preserves_ro _ rf d hroD,
      runSteps_preserves_ro _ rf g hroG,
      runSteps_preserves_ro _ rf h hroH]
  exact hValid

/-- Soundness 4b: invalidating `cell(188)` on a write to `h` preserves `CseValid`
    vacuously so the subsequent `loopUsePtr` recomputes `rf' g + rf' h`. -/
theorem baseAddCse_invalidate_on_write_sound
    (st : CseState) (dst : Reg) (val : Nat) (rf : RegFile)
    (hValid : CseValid st rf) :
    CseValid (cseOnWrite st dst) (writeReg rf dst val) := by
  cases he : st.entry with
  | none =>
    simp [cseOnWrite, he, CseValid]
  | some triple =>
    rcases triple with ⟨g, h, d⟩
    simp only [CseValid, he] at hValid
    simp only [cseOnWrite, he]
    by_cases hhit : (dst == h || dst == g || dst == d) = true
    · simp [hhit, CseValid]
    · simp only [hhit, Bool.false_eq_true, ↓reduceIte, CseValid]
      have hneH : h ≠ dst := by
        intro heq; subst heq; simp at hhit
      have hneG : g ≠ dst := by
        intro heq; subst heq; simp at hhit
      have hneD : d ≠ dst := by
        intro heq; subst heq; simp at hhit
      rw [he]
      dsimp only
      rw [writeReg_ne rf dst d val hneD,
          writeReg_ne rf dst g val hneG,
          writeReg_ne rf dst h val hneH]
      exact hValid

/-- Negative Counterexample 4 (`h ≥ r`): preserving `cell(188)/cell(189)` across
    a value-`if` when `h = r = 9` lets the arm overwrite `x9` (`32 -> 64`) while
    leaving stale base pointer `x24 = 0x1000 + 32` instead of `0x1000 + 64`. -/
theorem baseAddCse_hGeR_stale_unsound :
    let g : Reg := 20 -- pinned slice pointer (e.g. rows)
    let h : Reg := 9  -- offset register (rOff = u << 5)
    let d : Reg := 24 -- cached base-add register cell(184)
    let r : Reg := 9  -- scratch cursor NOT strictly greater than h
    let rf0 := writeReg (writeReg (writeReg (fun _ => 0) g 0x1000) h 32) d 0x1020
    let arm : List RegStep := [{ dst := 9, eval := fun _ => 64 }]
    let rfAfter := runSteps arm rf0
    h ≥ r ∧
    CseValid { entry := some (g, h, d) } rf0 ∧
    rfAfter d = 0x1020 ∧
    rfAfter g + rfAfter h = 0x1040 ∧
    ¬ CseValid { entry := some (g, h, d) } rfAfter := by
  refine ⟨by decide, by simp [CseValid, writeReg], by decide, by decide, ?_⟩
  simp [CseValid, runSteps, writeReg]

/-! ## 5. A Home Is Reused by Register, Not by Name (`aQ` in both passes) -/

/-- Where each variable lives. `let y := x` and a coalesced `if` give two
    variables the same register. -/
abbrev Homes := Var → Reg

def readVars (homes : Homes) (rf : RegFile) (vars : List Var) : List Nat :=
  vars.map fun v => rf (homes v)

/-- Soundness 5: register `r` may be overwritten when no variable that is read
    later lives in it. Every later read then sees the value it saw before. -/
theorem overwriteHome_sound (homes : Homes) (rf : RegFile) (r : Reg) (value : Nat)
    (later : List Var) (h : ∀ v, v ∈ later → homes v ≠ r) :
    readVars homes (writeReg rf r value) later = readVars homes rf later := by
  unfold readVars
  apply List.map_congr_left
  intro v hv
  exact writeReg_ne rf r (homes v) value (h v hv)

/-- Negative Counterexample 5: variable 0 is not read again, but its copy,
    variable 1, is. Asking about the name lets the write destroy the copy. -/
theorem overwriteHome_liveCopy_unsound :
    let homes : Homes := fun _ => 8
    let rf := writeReg (fun _ => 0) 8 10
    let later : List Var := [1]
    0 ∉ later ∧ homes 1 = homes 0 ∧
      readVars homes rf later = [10] ∧
      readVars homes (writeReg rf (homes 0) 11) later = [11] := by
  decide

/-! ## 6. `if x = 0 then 0 else x - 1` Without a Branch (`xlSatDec`) -/

/-- `sub $1, r` followed by `adc $0, r`: the borrow of the subtraction, which is
    set exactly for `x = 0`, is added back. -/
def subAdc (x : BitVec 64) : BitVec 64 :=
  (x - 1) + (if x.toNat < 1 then 1 else 0)

/-- Soundness 6: the pair computes the saturating decrement for every word. -/
theorem satDec_subAdc_sound (x : BitVec 64) :
    subAdc x = if x = 0 then 0 else x - 1 := by
  unfold subAdc
  by_cases h : x = 0
  · subst h; decide
  · have hn : ¬ x.toNat < 1 := by
      intro hlt
      exact h (BitVec.eq_of_toNat_eq (by simpa using Nat.lt_one_iff.mp hlt))
    split
    · contradiction
    · exact BitVec.add_zero _

/-- `test x, x; sub $1, r; cmove x, r` with `r = x`: the move is meant to keep
    `x = 0`, but it sees the flags of the subtraction, not those of the test. -/
def testSubCmove (x : BitVec 64) : BitVec 64 :=
  if x - 1 = 0 then x else x - 1

/-- Negative Counterexample 6: with the flags of the subtraction, 0 becomes
    2^64 - 1 and 1 stays 1. Both must give 0. -/
theorem satDec_testSubCmove_unsound :
    testSubCmove 0 = BitVec.ofNat 64 (2 ^ 64 - 1) ∧ testSubCmove 1 = 1 ∧
      subAdc 0 = 0 ∧ subAdc 1 = 0 := by
  decide

/-! ## Axiom Audit -/

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``runSteps_preserves_ro,
    ``coalesceEmptyElse_sound,
    ``coalesceEmptyElse_armObservesOrig,
    ``coalesceChain3_sound,
    ``coalesce_liveSibling_unsound,
    ``coalesce_preludeClobber_unsound,
    ``swap_matches_formula,
    ``cmp_37subG_not_swap_unsound,
    ``sext8_roundtrip_iff,
    ``sext8_roundtrip_of_fits,
    ``sext32_roundtrip_iff,
    ``sext32_roundtrip_of_fits,
    ``memCmpImm8_sound,
    ``memCmpImm8_symmetric_sound,
    ``memCmpImm32_sound,
    ``memCmpImm8_boundaries_ok,
    ``memCmpImm8_128_unsound,
    ``sysvCSReg_injective,
    ``monotone_cs_homes_disjoint,
    ``sysv_saveCS_disjoint_outgoingArgs,
    ``sysv_saveCS_arg10_overlap_unsound,
    ``stagedSelfTailSwap2_sound,
    ``unstagedSelfTailSwap2_cycle_unsound,
    ``aliasedHome_clobber_unsound,
    ``baseAddCse_preserve_across_if_sound,
    ``baseAddCse_invalidate_on_write_sound,
    ``baseAddCse_hGeR_stale_unsound,
    ``overwriteHome_sound,
    ``overwriteHome_liveCopy_unsound,
    ``satDec_subAdc_sound,
    ``satDec_testSubCmove_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopCoalesce: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopCoalesce
