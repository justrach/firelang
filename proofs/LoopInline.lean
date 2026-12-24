import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level Lean 4 soundness theorems and negative counterexamples for
-- Round 4 loop, addressing, inlining, and SIMD fill invariants:
--   * bootstrap/xloop.fire (x86-64 SIB scale-8 for Bit.shl(idx, 3) / idx * 8,
--     constant offsets folded once, and zero-frame inline leaf-loop lowering
--     xlInlineLoop)
--   * bootstrap/loop.fire (zero-frame inline leaf-loop lowering loopInlineCall,
--     short-circuit compound || / && guard rotation in loopEmit, and lets of
--     i * 8 that stay in the register of i, lRB)
--   * bootstrap/xbytes.fire (32-byte unrolled SSE2 fill64 with 16B and 8B tails)
--
-- Scope: model-level proofs of the mathematical invariants and failure
-- counterexamples. They do NOT prove end-to-end machine-code refinement of
-- bootstrap/*.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopInline

/-! ## 1. x86-64 SIB Scale-8 (`Bit.shl(idx, 3)` / `idx * 8`) -/

/-- Soundness 1: left-shifting a 64-bit index by 3 equals multiplying by 8
    modulo 2^64, so `(%base, %idx, 8)` with displacement `disp` computes the
    exact same effective address as `base + idx * 8 + disp`. -/
theorem sib_scale8_shl_eq_mul (base idx disp : BitVec 64) :
    base + (idx <<< 3#64) + disp = base + (idx * 8#64) + disp := by
  have hshl : idx <<< 3#64 = idx * 8#64 := by
    change idx <<< (3 : Nat) = idx * 8#64
    rw [BitVec.shiftLeft_eq_mul_twoPow]
    have hpow : BitVec.twoPow 64 3 = 8#64 := by decide
    rw [hpow]
  rw [hshl]

/-- Negative Counterexample 1: truncating the index to 32 bits before scaling
    by 8 drops bit 32, producing `0` instead of `0x8_0000_0000` for
    `idx = 0x1_0000_0000#64` (and thus corrupting the SIB effective address). -/
theorem sib_scale8_trunc32_unsound :
    let idx : BitVec 64 := 0x1_0000_0000#64
    let bad := ((idx.truncate 32).zeroExtend 64) <<< 3#64
    let spec := idx <<< 3#64
    bad = 0#64 ∧
    spec = 0x8_0000_0000#64 ∧
    bad ≠ spec := by
  decide

/-! ## 1a. A word of a `Buffer` in a register loop (`xlHeap` in `xloop.fire`)

The handle is the address of the allocation: the length, a second word, then the words themselves. The proof of `get` and
`set` gives `i < len`. The address is `[handle + i * 8 + 16]`, and the length is read at `[handle]`. -/

/-- The address of word `i` as the instruction computes it, with a SIB scale of `2 ^ k`. -/
def bufferWord (k : Nat) (handle i : BitVec 64) : BitVec 64 := handle + i <<< k + 16#64

/-- The word lies in the allocation of `16 + 8 * len` bytes and behind the two header words. -/
theorem bufferWord_sound (handle i : BitVec 64) (len : Nat) (fits : handle.toNat + (16 + 8 * len) ≤ 2 ^ 64)
    (inBounds : i.toNat < len) :
    (bufferWord 3 handle i).toNat = handle.toNat + 16 + 8 * i.toNat ∧
    handle.toNat + 16 ≤ (bufferWord 3 handle i).toNat ∧
    (bufferWord 3 handle i).toNat + 8 ≤ handle.toNat + (16 + 8 * len) := by
  have e : (bufferWord 3 handle i).toNat = handle.toNat + 16 + 8 * i.toNat := by
    simp only [bufferWord, BitVec.toNat_add, BitVec.toNat_shiftLeft, BitVec.toNat_ofNat, Nat.shiftLeft_eq]
    omega
  omega

/-- With a scale of 4, word 1 begins in the middle of word 0. -/
theorem bufferWord_scale4_unsound :
    (bufferWord 2 0x1000#64 1#64).toNat < (bufferWord 2 0x1000#64 0#64).toNat + 8 := by
  decide

/-! ## 1b. A constant offset is applied once (`xlDO`/`xlDB` in `xloop.fire`)

An index `i = x + k` may reach an access in two ways: as the parts `x` and `k`, when `k` becomes the
displacement of the address, or as a register that already holds `x + k`, when a let bound it. `xlDO`
and `xlDB` look through the let and still report `k`, so each user must ask which of the two it has. -/

/-- What the index register holds: the part `x`, or the whole index `x + k`. -/
inductive Held
  | part
  | whole

def Held.register (h : Held) (x k : BitVec 64) : BitVec 64 :=
  match h with
  | .part => x
  | .whole => x + k

/-- The invariant: the displacement is `k` for a part and 0 for a whole index. -/
def Held.displacement (h : Held) (k : BitVec 64) : BitVec 64 :=
  match h with
  | .part => k
  | .whole => 0#64

/-- Soundness 1b: with that displacement the address is `base + (x + k) * scale`, for each scale and for
    offsets that wrap. A scaled index has its displacement scaled as well (`(x - 1) * 8` gives -8). -/
theorem offset_once_sound (h : Held) (base x k scale : BitVec 64) :
    base + h.register x k * scale + h.displacement k * scale = base + (x + k) * scale := by
  cases h with
  | part => simp only [Held.register, Held.displacement, BitVec.add_mul]; ac_rfl
  | whole => simp [Held.register, Held.displacement]

/-- Folding `k` although the register holds the whole index gives the right address only for `k = 0`. -/
theorem offset_twice_iff (base x k : BitVec 64) :
    base + Held.whole.register x k + k = base + (x + k) ↔ k = 0#64 := by
  simp [Held.register]

/-- Negative Counterexample 1b: for `x = 7`, `k = 8` in a slice of 19 bytes the guard tests offset 15
    and passes, and the load of 4 bytes then uses offset 23, outside the slice. -/
theorem offset_twice_unsound :
    let x := 7#64
    let k := 8#64
    let len := 19#64
    Held.whole.register x k ≤ len - 4#64 ∧ ¬ Held.whole.register x k + k ≤ len - 4#64 := by
  decide

/-! ## 1c. A let `off := i * 8` stays in the register of `i` (`lRB`, `lRr` in `loop.fire`)

The register may stand for `i * 8` only while every reader of the let scales what it finds there: an
access through `[base, i, lsl #3]`, and the length test through `cmp len8, i, lsl #3`. Any other reader
would take it for `i`, so `lRr` then gives the let a register of its own. A let that already has its
own register (a hoisted one) must not be scaled again. No test is left out because of an earlier one:
that one may be about another slice. -/

/-- How an instruction uses the register of a let. -/
inductive Reader
  | scaled
  | plain
  deriving DecidableEq

def Reader.sees (r : Reader) (reg : BitVec 64) : BitVec 64 :=
  match r with
  | .scaled => reg <<< 3#64
  | .plain => reg

/-- Soundness 1c: a reader finds the value of the let in the register of `i` for every `i`, those whose
    product wraps included, if and only if it scales. -/
theorem kept_index_iff (r : Reader) : (∀ i : BitVec 64, r.sees i = i * 8#64) ↔ r = .scaled := by
  cases r with
  | scaled =>
    simp only [iff_true]
    intro i
    have h := sib_scale8_shl_eq_mul 0#64 i 0#64
    rwa [BitVec.zero_add, BitVec.zero_add, BitVec.add_zero, BitVec.add_zero] at h
  | plain =>
    simp only [reduceCtorEq, iff_false]
    intro h
    exact absurd (h 1#64) (by decide)

/-- The length test `len - 8 < off` on the register of `i` is the test on `i * 8`. -/
theorem kept_index_test_sound (i len8 : BitVec 64) :
    len8 < Reader.scaled.sees i ↔ len8 < i * 8#64 := by
  rw [(kept_index_iff .scaled).mpr rfl i]

/-- Negative Counterexample 1c: with `i = 8` and 64 bytes the unscaled test passes offset 64. -/
theorem kept_index_plain_test_unsound :
    let i := 8#64
    let len := 64#64
    ¬ len - 8#64 < Reader.plain.sees i ∧ len - 8#64 < i * 8#64 ∧ ¬ i * 8#64 < len := by
  decide

/-- Negative Counterexample 1d: a register that holds `i * 8` itself and is scaled once more. -/
theorem kept_index_own_register_unsound :
    let i := 1#64
    Reader.scaled.sees (i * 8#64) ≠ i * 8#64 := by
  decide

/-- Negative Counterexample 1e: `i <= (lenA - 8) / 8` for a slice of 64 bytes does not make the test
    `i * 8 > lenB - 8` redundant for another one of 16. -/
theorem kept_index_other_slice_unsound :
    let i := 7#64
    let lenA := 64#64
    let lenB := 16#64
    i ≤ (lenA - 8#64) / 8#64 ∧ i * 8#64 ≤ lenA - 8#64 ∧ lenB - 8#64 < i * 8#64 := by
  decide

/-! ## 1d. An offset as one signed byte (`xlDO` in `xloop.fire`, `xSib` in `x64.fire`)

`x * 2^s + k` with `k < 128` and `x * 2^s - k` with `k <= 128` are addresses of a single load or store of
1, 4 or 8 bytes. All arithmetic is modulo 2^64, as in the index that the checker proved in bounds. -/

/-- `[base + idx * 2^s + disp8]`: the processor extends the sign of the byte. -/
def sibAddr (base idx : BitVec 64) (s : Nat) (disp : BitVec 8) : BitVec 64 :=
  base + (idx <<< s) + disp.signExtend 64

/-- Soundness 1f: for `k < 128` the lowest byte of `k` gives `base + (x * 2^s + k)`. -/
theorem disp8_plus_sound (base x : BitVec 64) (s : Nat) (k : BitVec 64) (hk : k < 128#64) :
    sibAddr base x s (k.setWidth 8) = base + ((x <<< s) + k) := by
  have h : (k.setWidth 8).signExtend 64 = k := by
    have hn : k.toNat < 128 := by simpa [BitVec.lt_def] using hk
    apply BitVec.eq_of_toNat_eq
    rw [BitVec.toNat_signExtend, BitVec.toNat_setWidth, BitVec.toNat_setWidth, BitVec.msb_eq_decide, BitVec.toNat_setWidth]
    have hm : k.toNat % 2 ^ 8 = k.toNat := Nat.mod_eq_of_lt (by omega)
    simp only [hm]
    have : ¬ 2 ^ (8 - 1) ≤ k.toNat := by omega
    simp only [this, decide_false, Bool.false_eq_true, ite_false]
    omega
  rw [sibAddr, h, BitVec.add_assoc]

/-- For `0 < k <= 128` the lowest byte of `-k` gives `base + (x * 2^s - k)`. -/
theorem disp8_minus_sound (base x : BitVec 64) (s : Nat) (k : BitVec 64) (h0 : 0#64 < k) (hk : k ≤ 128#64) :
    sibAddr base x s ((0#64 - k).setWidth 8) = base + ((x <<< s) - k) := by
  have h : ((0#64 - k).setWidth 8).signExtend 64 = 0#64 - k := by
    have h1 : 0 < k.toNat := by simpa [BitVec.lt_def] using h0
    have h2 : k.toNat ≤ 128 := by simpa [BitVec.le_def] using hk
    have hz : (0#64 - k).toNat = 2 ^ 64 - k.toNat := by
      rw [BitVec.toNat_sub, BitVec.toNat_ofNat]; omega
    apply BitVec.eq_of_toNat_eq
    rw [BitVec.toNat_signExtend, BitVec.toNat_setWidth, BitVec.toNat_setWidth, BitVec.msb_eq_decide, BitVec.toNat_setWidth, hz]
    have hb : (2 ^ 64 - k.toNat) % 2 ^ 8 = 256 - k.toNat := by omega
    simp only [hb]
    have : 2 ^ (8 - 1) ≤ 256 - k.toNat := by omega
    simp only [this, decide_true, ite_true]
    omega
  rw [sibAddr, h, BitVec.add_assoc, BitVec.sub_eq_add_neg (x := x <<< s), BitVec.zero_sub]

/-- Negative Counterexample 1f: both limits are exact. 128 and -129 are read as -128 and 127. -/
theorem disp8_plus_128_unsound : sibAddr 4096#64 0#64 2 ((128#64).setWidth 8) ≠ 4096#64 + ((0#64 <<< 2) + 128#64) := by decide
theorem disp8_minus_129_unsound :
    sibAddr 4096#64 0#64 2 ((0#64 - 129#64).setWidth 8) ≠ 4096#64 + ((0#64 <<< 2) - 129#64) := by decide

/-! ## 2. Zero-Frame Inline Leaf-Loop Lowering (`loop.fire` & `xloop.fire`) -/

abbrev Reg := Fin 16
abbrev RegFile := Reg → Nat

def writeReg (rf : RegFile) (r : Reg) (v : Nat) : RegFile :=
  fun k => if k == r then v else rf k

@[simp] theorem read_writeReg_self (rf : RegFile) (r : Reg) (v : Nat) :
    writeReg rf r v r = v := by
  simp [writeReg]

@[simp] theorem read_writeReg_ne (rf : RegFile) (r k : Reg) (v : Nat) (h : k ≠ r) :
    writeReg rf r v k = rf k := by
  have hne : (k == r) = false := beq_eq_false_iff_ne.mpr h
  simp [writeReg, hne]

/-- Model of a self-tail leaf helper `H(inv, mut0)` with no early function-level
    `ret`: `if exitCond inv m then retExpr inv m else H(inv, innerStep inv m)`. -/
structure LeafLoop where
  exitCond  : Nat → Nat → Bool
  retExpr   : Nat → Nat → Nat
  innerStep : Nat → Nat → Nat

/-- Reference framed evaluation of `H(inv, m)` returning `(result, remainingFuel)`. -/
def evalLeafRef (H : LeafLoop) (inv m : Nat) : Nat → Option (Nat × Nat)
  | 0 => none
  | fuel + 1 =>
    if H.exitCond inv m then some (H.retExpr inv m, fuel)
    else evalLeafRef H inv (H.innerStep inv m) fuel

private theorem evalLeafRef_lt (H : LeafLoop) (inv m fuel y fuel' : Nat)
    (h : evalLeafRef H inv m fuel = some (y, fuel')) :
    fuel' < fuel := by
  induction fuel generalizing m with
  | zero => cases h
  | succ f ih =>
    simp only [evalLeafRef] at h
    split at h
    · cases h; omega
    · have := ih (H.innerStep inv m) h; omega

/-- Reference outer loop invoking `let y := H(inv, initMut inv outerMut); ...`
    with an outer value `live` preserved across the call to `H`. -/
def evalOuterRef (H : LeafLoop)
    (outerExit : Nat → Nat → Bool)
    (outerRet  : Nat → Nat → Nat)
    (initMut   : Nat → Nat → Nat)
    (afterStep : Nat → Nat → Nat → Nat)
    (inv outerMut : Nat) : Nat → Option Nat
  | 0 => none
  | fuel + 1 =>
    if outerExit inv outerMut then some (outerRet inv outerMut)
    else
      match _ : evalLeafRef H inv (initMut inv outerMut) fuel with
      | none => none
      | some (y, fuel') =>
        evalOuterRef H outerExit outerRet initMut afterStep inv
          (afterStep outerMut inv y) fuel'
termination_by fuel => fuel
decreasing_by
  have hlt := evalLeafRef_lt H inv (initMut inv outerMut) fuel y fuel' (by assumption)
  omega

/-- Rotated inlined inner loop (`jmp L_test; L_body: mut := step(inv, mut);
    L_test: if !exitCond(inv, mut) then jmp L_body`), aliasing `invReg` in place
    and mutating only dedicated `mutReg`. -/
def evalLeafInlinedTest (H : LeafLoop) (invReg mutReg : Reg) (rf : RegFile) :
    Nat → Option (RegFile × Nat)
  | 0 => none
  | fuel + 1 =>
    if H.exitCond (rf invReg) (rf mutReg) then some (rf, fuel)
    else
      let rf' := writeReg rf mutReg (H.innerStep (rf invReg) (rf mutReg))
      evalLeafInlinedTest H invReg mutReg rf' fuel

private theorem evalLeafInlinedTest_lt (H : LeafLoop) (invReg mutReg : Reg)
    (rf rf' : RegFile) (fuel fuel' : Nat)
    (h : evalLeafInlinedTest H invReg mutReg rf fuel = some (rf', fuel')) :
    fuel' < fuel := by
  induction fuel generalizing rf with
  | zero => cases h
  | succ f ih =>
    simp only [evalLeafInlinedTest] at h
    split at h
    · cases h; omega
    · have := ih _ h; omega

/-- Zero-frame outer loop with `H` inlined using registers `(invReg, liveReg, mutReg)`.
    Note `liveReg` holds `outerMut` across `H` and is read by `afterStep`. -/
def evalOuterInlined (H : LeafLoop)
    (outerExit : Nat → Nat → Bool)
    (outerRet  : Nat → Nat → Nat)
    (initMut   : Nat → Nat → Nat)
    (afterStep : Nat → Nat → Nat → Nat)
    (invReg liveReg mutReg : Reg)
    (rf : RegFile) : Nat → Option Nat
  | 0 => none
  | fuel + 1 =>
    if outerExit (rf invReg) (rf liveReg) then some (outerRet (rf invReg) (rf liveReg))
    else
      let rf0 := writeReg rf mutReg (initMut (rf invReg) (rf liveReg))
      match _ : evalLeafInlinedTest H invReg mutReg rf0 fuel with
      | none => none
      | some (rf1, fuel') =>
        let y := H.retExpr (rf1 invReg) (rf1 mutReg)
        let rf2 := writeReg rf1 liveReg (afterStep (rf1 liveReg) (rf1 invReg) y)
        evalOuterInlined H outerExit outerRet initMut afterStep
          invReg liveReg mutReg rf2 fuel'
termination_by fuel => fuel
decreasing_by
  have hlt := evalLeafInlinedTest_lt H invReg mutReg rf0 rf1 fuel fuel' (by assumption)
  omega

private theorem evalLeafInlinedTest_sim (H : LeafLoop)
    (invReg liveReg mutReg : Reg)
    (h_inv_mut : invReg ≠ mutReg)
    (h_live_mut : liveReg ≠ mutReg)
    (rf : RegFile) (fuel : Nat) :
    match evalLeafInlinedTest H invReg mutReg rf fuel with
    | none => evalLeafRef H (rf invReg) (rf mutReg) fuel = none
    | some (rf', fuel') =>
      rf' invReg = rf invReg ∧
      rf' liveReg = rf liveReg ∧
      evalLeafRef H (rf invReg) (rf mutReg) fuel =
        some (H.retExpr (rf' invReg) (rf' mutReg), fuel') := by
  induction fuel generalizing rf with
  | zero => rfl
  | succ f ih =>
    simp only [evalLeafInlinedTest, evalLeafRef]
    by_cases hc : H.exitCond (rf invReg) (rf mutReg) = true
    · simp [hc]
    · have hcf : H.exitCond (rf invReg) (rf mutReg) = false := by
        cases h : H.exitCond (rf invReg) (rf mutReg) <;> simp_all
      simp only [hcf, Bool.false_eq_true, ↓reduceIte]
      have hinv : writeReg rf mutReg (H.innerStep (rf invReg) (rf mutReg)) invReg = rf invReg :=
        read_writeReg_ne rf mutReg invReg _ h_inv_mut
      have hlive : writeReg rf mutReg (H.innerStep (rf invReg) (rf mutReg)) liveReg = rf liveReg :=
        read_writeReg_ne rf mutReg liveReg _ h_live_mut
      have hmut : writeReg rf mutReg (H.innerStep (rf invReg) (rf mutReg)) mutReg =
          H.innerStep (rf invReg) (rf mutReg) :=
        read_writeReg_self rf mutReg _
      have hstep := ih (writeReg rf mutReg (H.innerStep (rf invReg) (rf mutReg)))
      rw [hinv, hlive, hmut] at hstep
      exact hstep

/-- Soundness 2: when `mutReg` is disjoint from both the in-place aliased
    `invReg` and the live outer register `liveReg` (and `invReg ≠ liveReg`),
    zero-frame inlining of a leaf loop with no early function-level `ret`
    is fuel-for-fuel equivalent to the framed outer loop calling `H`. -/
theorem inlineLeafLoop_sound (H : LeafLoop)
    (outerExit : Nat → Nat → Bool)
    (outerRet  : Nat → Nat → Nat)
    (initMut   : Nat → Nat → Nat)
    (afterStep : Nat → Nat → Nat → Nat)
    (invReg liveReg mutReg : Reg)
    (h_inv_mut : invReg ≠ mutReg)
    (h_live_mut : liveReg ≠ mutReg)
    (h_inv_live : invReg ≠ liveReg)
    (rf : RegFile) (fuel : Nat) :
    evalOuterInlined H outerExit outerRet initMut afterStep invReg liveReg mutReg rf fuel =
      evalOuterRef H outerExit outerRet initMut afterStep (rf invReg) (rf liveReg) fuel := by
  induction fuel using Nat.strongRecOn generalizing rf with
  | ind fuel ih =>
    cases fuel with
    | zero => unfold evalOuterInlined evalOuterRef; rfl
    | succ f =>
      simp only [evalOuterInlined, evalOuterRef]
      by_cases hc : outerExit (rf invReg) (rf liveReg) = true
      · simp [hc]
      · have hcf : outerExit (rf invReg) (rf liveReg) = false := by
          cases h : outerExit (rf invReg) (rf liveReg) <;> simp_all
        simp only [hcf, Bool.false_eq_true, ↓reduceIte]
        let rf0 := writeReg rf mutReg (initMut (rf invReg) (rf liveReg))
        have hinv0 : rf0 invReg = rf invReg := read_writeReg_ne rf mutReg invReg _ h_inv_mut
        have hlive0 : rf0 liveReg = rf liveReg := read_writeReg_ne rf mutReg liveReg _ h_live_mut
        have hmut0 : rf0 mutReg = initMut (rf invReg) (rf liveReg) := read_writeReg_self rf mutReg _
        have hsim := evalLeafInlinedTest_sim H invReg liveReg mutReg h_inv_mut h_live_mut rf0 f
        split
        · rename_i hres
          rw [hres, hinv0, hmut0] at hsim
          split
          · rfl
          · rename_i y fuel' hlr
            rw [hsim] at hlr
            cases hlr
        · rename_i rf1 fuel' hres
          rw [hres, hinv0, hlive0, hmut0] at hsim
          obtain ⟨hinv1, hlive1, href⟩ := hsim
          split
          · rename_i hlr
            rw [href] at hlr
            cases hlr
          · rename_i y fuel'' hlr
            rw [href] at hlr
            cases hlr
            have hlt : fuel' < f + 1 := by
              have := evalLeafInlinedTest_lt H invReg mutReg rf0 rf1 f fuel' hres
              omega
            have hnext := ih fuel' hlt (writeReg rf1 liveReg (afterStep (rf1 liveReg) (rf1 invReg) (H.retExpr (rf1 invReg) (rf1 mutReg))))
            have hinv2 : writeReg rf1 liveReg (afterStep (rf1 liveReg) (rf1 invReg) (H.retExpr (rf1 invReg) (rf1 mutReg))) invReg = rf invReg := by
              rw [read_writeReg_ne _ _ _ _ h_inv_live, hinv1]
            have hlive2 : writeReg rf1 liveReg (afterStep (rf1 liveReg) (rf1 invReg) (H.retExpr (rf1 invReg) (rf1 mutReg))) liveReg =
                afterStep (rf liveReg) (rf invReg) (H.retExpr (rf1 invReg) (rf1 mutReg)) := by
              rw [read_writeReg_self, hlive1, hinv1]
            rw [hinv2, hlive2] at hnext
            exact hnext

/-- Negative Counterexample 2(i): aliasing the mutated inner parameter `mutReg`
    onto the live outer register `liveReg` (`mutReg = liveReg = r1`) clobbers
    `liveOuter` when `H` runs, producing `99 + 10 = 109` instead of `7 + 10 = 17`. -/
theorem inlineLeafLoop_alias_mut_clobbers_outer_unsound :
    let H : LeafLoop := {
      exitCond  := fun _ m => m == 99
      retExpr   := fun _ _ => 10
      innerStep := fun _ m => m + 1
    }
    let outerExit : Nat → Nat → Bool := fun inv live => live != 7 || inv == 0
    let outerRet  : Nat → Nat → Nat  := fun _ live => live
    let initMut   : Nat → Nat → Nat  := fun _ _ => 98
    let afterStep : Nat → Nat → Nat → Nat := fun live _ y => live + y
    let r0 : Reg := ⟨0, by omega⟩
    let r1 : Reg := ⟨1, by omega⟩
    let rf : RegFile := writeReg (writeReg (fun _ => 0) r0 1) r1 7
    let spec := evalOuterRef H outerExit outerRet initMut afterStep 1 7 6
    let bad  := evalOuterInlined H outerExit outerRet initMut afterStep r0 r1 r1 rf 6
    spec = some 17 ∧
    bad = some 109 ∧
    bad ≠ spec := by
  dsimp only
  have hs : evalOuterRef
      { exitCond := fun _ m => m == 99, retExpr := fun _ _ => 10, innerStep := fun _ m => m + 1 }
      (fun inv live => live != 7 || inv == 0) (fun _ live => live) (fun _ _ => 98)
      (fun live _ y => live + y) 1 7 6 = some 17 := by
    simp [evalOuterRef, evalLeafRef]
  have hb : evalOuterInlined
      { exitCond := fun _ m => m == 99, retExpr := fun _ _ => 10, innerStep := fun _ m => m + 1 }
      (fun inv live => live != 7 || inv == 0) (fun _ live => live) (fun _ _ => 98)
      (fun live _ y => live + y) ⟨0, by omega⟩ ⟨1, by omega⟩ ⟨1, by omega⟩
      (writeReg (writeReg (fun _ => 0) ⟨0, by omega⟩ 1) ⟨1, by omega⟩ 7) 6 = some 109 := by
    simp [evalOuterInlined, evalLeafInlinedTest, writeReg]
  rw [hs, hb]
  decide

/-- Inner loop step that may contain an early function-level `ret`. -/
inductive EarlyStep where
  | earlyRet (v : Nat)
  | done (v : Nat)
  | cont (m' : Nat)

/-- Reference call to `H` returning `earlyRet` as the value of `let y := H(...)`
    so the outer loop continues with `afterStep`. -/
def evalEarlyRef (step : Nat → EarlyStep) (m : Nat) : Nat → Option (Nat × Nat)
  | 0 => none
  | fuel + 1 =>
    match step m with
    | .earlyRet v => some (v, fuel)
    | .done v => some (v, fuel)
    | .cont m' => evalEarlyRef step m' fuel

/-- Buggy inlining: emits a function-level `ret` for `.earlyRet v`, exiting the
    entire outer function immediately instead of binding `y := v`. -/
def evalOuterEarlyInlined (step : Nat → EarlyStep) (afterStep : Nat → Nat) (m : Nat) :
    Nat → Option Nat
  | 0 => none
  | fuel + 1 =>
    match step m with
    | .earlyRet v => some v
    | .done v => some (afterStep v)
    | .cont m' => evalOuterEarlyInlined step afterStep m' fuel

/-- Negative Counterexample 2(ii): inlining a helper with an early function-level
    `ret` exits the outer loop prematurely with `42`, skipping `afterStep`
    (whose true result is `afterStep 42 = 142`). -/
theorem inlineLeafLoop_early_ret_exits_outer_unsound :
    let step : Nat → EarlyStep := fun m => if m = 0 then .earlyRet 42 else .cont (m - 1)
    let afterStep : Nat → Nat := fun y => y + 100
    let spec : Option Nat :=
      match evalEarlyRef step 1 4 with
      | none => none
      | some (y, _) => some (afterStep y)
    let bad := evalOuterEarlyInlined step afterStep 1 4
    spec = some 142 ∧
    bad = some 42 ∧
    bad ≠ spec := by
  decide

/-! ## 3. 32-Byte Unrolled SSE2 `fill64` (`xbytes.fire`) -/

abbrev ByteMem := Nat → UInt8

/-- Little-endian byte `k` (0..7) of a 64-bit word. -/
def wordByte (val : BitVec 64) (k : Nat) : UInt8 :=
  UInt8.ofNat ((val.toNat >>> (k * 8)) % 256)

/-- Write one 64-bit word (8 bytes) at `[off, off + 8)`. -/
def writeU64 (m : ByteMem) (off : Nat) (val : BitVec 64) : ByteMem :=
  fun addr =>
    if off ≤ addr ∧ addr < off + 8 then wordByte val (addr - off)
    else m addr

/-- Write two consecutive 64-bit words (16-byte `movdqu` of broadcast `xmm0`). -/
def writeU64x2 (m : ByteMem) (off : Nat) (val : BitVec 64) : ByteMem :=
  writeU64 (writeU64 m off val) (off + 8) val

/-- Write four consecutive 64-bit words (32-byte `2 x movdqu`). -/
def writeU64x4 (m : ByteMem) (off : Nat) (val : BitVec 64) : ByteMem :=
  writeU64x2 (writeU64x2 m off val) (off + 16) val

/-- Scalar 8-byte reference loop filling `[off, off + ((endOff - off) / 8) * 8)`. -/
def fill64Scalar (m : ByteMem) (off endOff : Nat) (val : BitVec 64) : Nat → ByteMem
  | 0 => m
  | fuel + 1 =>
    if off ≤ endOff ∧ endOff - off ≥ 8 then
      fill64Scalar (writeU64 m off val) (off + 8) endOff val fuel
    else
      m

/-- 32-byte loop phase (4 × `u64` per iteration). -/
def fill64Loop32 (m : ByteMem) (off endOff : Nat) (val : BitVec 64) : Nat → ByteMem × Nat
  | 0 => (m, off)
  | fuel + 1 =>
    if off ≤ endOff ∧ endOff - off ≥ 32 then
      fill64Loop32 (writeU64x4 m off val) (off + 32) endOff val fuel
    else
      (m, off)

/-- Full 32B loop + 16B step + 8B scalar tail matching `xbytes.fire`. -/
def fill64Unrolled (m : ByteMem) (off endOff : Nat) (val : BitVec 64) (fuel32 : Nat) : ByteMem :=
  let (m1, off1) := fill64Loop32 m off endOff val fuel32
  let (m2, off2) :=
    if off1 ≤ endOff ∧ endOff - off1 ≥ 16 then
      (writeU64x2 m1 off1 val, off1 + 16)
    else
      (m1, off1)
  if off2 ≤ endOff ∧ endOff - off2 ≥ 8 then
    writeU64 m2 off2 val
  else
    m2

/-- Closed-form byte value of filling `k` consecutive 8-byte words starting at `off`. -/
def fill64Spec (m : ByteMem) (off k : Nat) (val : BitVec 64) (addr : Nat) : UInt8 :=
  if off ≤ addr ∧ addr < off + k * 8 then wordByte val ((addr - off) % 8)
  else m addr

private theorem writeU64_fill64Spec (m : ByteMem) (off k : Nat) (val : BitVec 64) (addr : Nat) :
    writeU64 (fun a => fill64Spec m off k val a) (off + k * 8) val addr =
      fill64Spec m off (k + 1) val addr := by
  unfold writeU64 fill64Spec
  by_cases hnew : off + k * 8 ≤ addr ∧ addr < off + k * 8 + 8
  · have htot : off ≤ addr ∧ addr < off + (k + 1) * 8 := by omega
    have hmod : addr - (off + k * 8) = (addr - off) % 8 := by omega
    simp [hnew, htot, hmod]
  · by_cases hold : off ≤ addr ∧ addr < off + k * 8
    · have htot : off ≤ addr ∧ addr < off + (k + 1) * 8 := by omega
      simp [hnew, hold, htot]
    · have hnot : ¬ (off ≤ addr ∧ addr < off + (k + 1) * 8) := by omega
      simp [hnew, hold, hnot]

private theorem fill64Scalar_eq_spec (m : ByteMem) (off endOff : Nat) (val : BitVec 64)
    (fuel : Nat) (hle : off ≤ endOff) (hfuel : (endOff - off) / 8 ≤ fuel) (addr : Nat) :
    fill64Scalar m off endOff val fuel addr =
      fill64Spec m off ((endOff - off) / 8) val addr := by
  suffices aux : ∀ (f o : Nat) (mx : ByteMem),
      o ≤ endOff → (endOff - o) / 8 ≤ f →
      fill64Scalar mx o endOff val f addr = fill64Spec mx o ((endOff - o) / 8) val addr by
    exact aux fuel off m hle hfuel
  intro f
  induction f with
  | zero =>
    intro o mx hle' hf'
    have hz : (endOff - o) / 8 = 0 := by omega
    unfold fill64Scalar fill64Spec
    rw [hz, ite_eq_right (by omega)]
  | succ f ih =>
    intro o mx hle' hf'
    simp only [fill64Scalar]
    by_cases hge : o ≤ endOff ∧ endOff - o ≥ 8
    · rw [ite_eq_left hge]
      have hle2 : o + 8 ≤ endOff := by omega
      have hdiv : (endOff - o) / 8 = (endOff - (o + 8)) / 8 + 1 := by omega
      have hf2 : (endOff - (o + 8)) / 8 ≤ f := by omega
      rw [ih (o + 8) (writeU64 mx o val) hle2 hf2]
      unfold fill64Spec writeU64
      by_cases h1 : o + 8 ≤ addr ∧ addr < o + 8 + (endOff - (o + 8)) / 8 * 8
      · have htot : o ≤ addr ∧ addr < o + (endOff - o) / 8 * 8 := by omega
        have hmod : (addr - (o + 8)) % 8 = (addr - o) % 8 := by omega
        rw [ite_eq_left h1, ite_eq_left htot, hmod]
      · by_cases h0 : o ≤ addr ∧ addr < o + 8
        · have htot : o ≤ addr ∧ addr < o + (endOff - o) / 8 * 8 := by omega
          have hmod : addr - o = (addr - o) % 8 := by omega
          rw [ite_eq_right h1, ite_eq_left h0, ite_eq_left htot, ← hmod]
        · have hnot : ¬ (o ≤ addr ∧ addr < o + (endOff - o) / 8 * 8) := by omega
          rw [ite_eq_right h1, ite_eq_right h0, ite_eq_right hnot]
    · rw [ite_eq_right hge]
      have hz : (endOff - o) / 8 = 0 := by omega
      unfold fill64Spec
      rw [hz, ite_eq_right (by omega)]

private theorem writeU64_eq_spec_step (m0 m : ByteMem) (base k : Nat) (val : BitVec 64)
    (hcur : ∀ a, m a = fill64Spec m0 base k val a) (addr : Nat) :
    writeU64 m (base + k * 8) val addr = fill64Spec m0 base (k + 1) val addr := by
  have heq : m = fun a => fill64Spec m0 base k val a := funext hcur
  rw [heq]
  exact writeU64_fill64Spec m0 base k val addr

private theorem fill64Loop32_inv (m0 : ByteMem) (base endOff : Nat) (val : BitVec 64)
    (fuel32 k : Nat) (m : ByteMem) (off : Nat)
    (hoff : off = base + k * 8)
    (hle : off ≤ endOff)
    (hfuel : (endOff - off) / 32 ≤ fuel32)
    (hm : ∀ a, m a = fill64Spec m0 base k val a) :
    let (m', off') := fill64Loop32 m off endOff val fuel32
    ∃ k', off' = base + k' * 8 ∧ off' ≤ endOff ∧ endOff - off' < 32 ∧
      (∀ a, m' a = fill64Spec m0 base k' val a) := by
  induction fuel32 generalizing k m off with
  | zero =>
    have hlt : endOff - off < 32 := by omega
    exact ⟨k, hoff, hle, hlt, hm⟩
  | succ f ih =>
    simp only [fill64Loop32]
    by_cases hge : off ≤ endOff ∧ endOff - off ≥ 32
    · rw [ite_eq_left hge]
      have hm1 : ∀ a, writeU64 m off val a = fill64Spec m0 base (k + 1) val a := by
        intro a; rw [hoff]; exact writeU64_eq_spec_step m0 m base k val hm a
      have hm2 : ∀ a, writeU64 (writeU64 m off val) (off + 8) val a =
          fill64Spec m0 base (k + 2) val a := by
        intro a
        have ho : off + 8 = base + (k + 1) * 8 := by omega
        rw [ho]
        exact writeU64_eq_spec_step m0 _ base (k + 1) val hm1 a
      have hm3 : ∀ a, writeU64 (writeU64 (writeU64 m off val) (off + 8) val) (off + 16) val a =
          fill64Spec m0 base (k + 3) val a := by
        intro a
        have ho : off + 16 = base + (k + 2) * 8 := by omega
        rw [ho]
        exact writeU64_eq_spec_step m0 _ base (k + 2) val hm2 a
      have hm4 : ∀ a, writeU64x4 m off val a = fill64Spec m0 base (k + 4) val a := by
        intro a
        have ho : off + 16 + 8 = base + (k + 3) * 8 := by omega
        unfold writeU64x4 writeU64x2
        rw [ho]
        exact writeU64_eq_spec_step m0 _ base (k + 3) val hm3 a
      exact ih (k + 4) (writeU64x4 m off val) (off + 32) (by omega) (by omega) (by omega) hm4
    · rw [ite_eq_right hge]
      have hlt : endOff - off < 32 := by omega
      exact ⟨k, hoff, hle, hlt, hm⟩

/-- Soundness 3: for every initial memory, range `off ≤ endOff`, 64-bit value,
    and sufficient fuel, the 32B (4 × u64) + 16B (2 × u64) + 8B scalar tail
    `fill64Unrolled` writes the exact same bytes as `fill64Scalar` at every
    address and leaves every byte outside `[off, endOff)` unchanged. -/
theorem fill64_unrolled32_sound (m : ByteMem) (off endOff : Nat) (val : BitVec 64)
    (fuel32 fuelScalar : Nat)
    (hle : off ≤ endOff)
    (hfuel32 : (endOff - off) / 32 ≤ fuel32)
    (hfuelS : (endOff - off) / 8 ≤ fuelScalar) :
    (∀ addr, fill64Unrolled m off endOff val fuel32 addr =
      fill64Scalar m off endOff val fuelScalar addr) ∧
    (∀ addr, (addr < off ∨ endOff ≤ addr) →
      fill64Unrolled m off endOff val fuel32 addr = m addr) := by
  have hm0 : ∀ a, m a = fill64Spec m off 0 val a := by
    intro a
    unfold fill64Spec
    rw [ite_eq_right (by omega)]
  have hloop := fill64Loop32_inv m off endOff val fuel32 0 m off rfl hle hfuel32 hm0
  have heq_spec : ∀ addr, fill64Unrolled m off endOff val fuel32 addr =
      fill64Spec m off ((endOff - off) / 8) val addr := by
    intro addr
    unfold fill64Unrolled
    cases hl : fill64Loop32 m off endOff val fuel32 with
    | mk m1 off1 =>
      rw [hl] at hloop
      obtain ⟨k1, hoff1, hle1, hrem1, hm1⟩ := hloop
      dsimp only
      by_cases h16 : off1 ≤ endOff ∧ endOff - off1 ≥ 16
      · rw [ite_eq_left h16]
        have hm1a : ∀ a, writeU64 m1 off1 val a = fill64Spec m off (k1 + 1) val a := by
          intro a; rw [hoff1]; exact writeU64_eq_spec_step m m1 off k1 val hm1 a
        have hm2 : ∀ a, writeU64x2 m1 off1 val a = fill64Spec m off (k1 + 2) val a := by
          intro a
          have ho : off1 + 8 = off + (k1 + 1) * 8 := by omega
          unfold writeU64x2; rw [ho]
          exact writeU64_eq_spec_step m _ off (k1 + 1) val hm1a a
        by_cases h8 : off1 + 16 ≤ endOff ∧ endOff - (off1 + 16) ≥ 8
        · rw [ite_eq_left h8]
          have ho : off1 + 16 = off + (k1 + 2) * 8 := by omega
          have hk : k1 + 3 = (endOff - off) / 8 := by omega
          rw [ho, writeU64_eq_spec_step m _ off (k1 + 2) val hm2 addr, hk]
        · rw [ite_eq_right h8]
          dsimp only
          have hk : k1 + 2 = (endOff - off) / 8 := by omega
          rw [hm2 addr, hk]
      · rw [ite_eq_right h16]
        by_cases h8 : off1 ≤ endOff ∧ endOff - off1 ≥ 8
        · rw [ite_eq_left h8]
          have hk : k1 + 1 = (endOff - off) / 8 := by omega
          rw [hoff1, writeU64_eq_spec_step m m1 off k1 val hm1 addr, hk]
        · rw [ite_eq_right h8]
          dsimp only
          have hk : k1 = (endOff - off) / 8 := by omega
          rw [hm1 addr, hk]
  refine ⟨?_, ?_⟩
  · intro addr
    rw [heq_spec addr, fill64Scalar_eq_spec m off endOff val fuelScalar hle hfuelS addr]
  · intro addr hout
    rw [heq_spec addr]
    unfold fill64Spec
    have hnot : ¬ (off ≤ addr ∧ addr < off + (endOff - off) / 8 * 8) := by omega
    simp [hnot]

/-- Buggy 32-byte loop using the off-by-8 guard `rem ≥ 24` instead of `rem ≥ 32`. -/
def fill64Buggy32Step (m : ByteMem) (off endOff : Nat) (val : BitVec 64) : ByteMem :=
  if off ≤ endOff ∧ endOff - off ≥ 24 then writeU64x4 m off val else m

/-- Negative Counterexample 3: with `off = 0`, `endOff = 24`, and canary `0xCC`,
    the off-by-8 guard `rem ≥ 24` emits a 32-byte write and overwrites byte `24`
    past `endOff` with `0x88`. -/
theorem fill64_unroll32_guard24_overwrites_unsound :
    let m : ByteMem := fun _ => 0xCC
    let val : BitVec 64 := 0x1122334455667788#64
    let bad := fill64Buggy32Step m 0 24 val
    let spec := fill64Unrolled m 0 24 val 1
    bad 24 = 0x88 ∧
    spec 24 = 0xCC ∧
    bad 24 ≠ spec 24 := by
  decide

/-! ## 4. Short-Circuit Compound Guard Rotation (`loop.fire` `loopEmit`) -/

inductive GuardEval where
  | ok (b : Bool)
  | oob
  deriving DecidableEq, Repr

/-- Rotated short-circuit `b1 || b2` guard (`loopEmit`): tests `g1`; if `true`
    exits without forcing `g2`; only when `g1 = false` forces `g2`. -/
def evalOrSC (g1 : GuardEval) (g2 : Unit → GuardEval) : GuardEval :=
  match g1 with
  | .ok true => .ok true
  | .ok false => g2 ()
  | .oob => .oob

/-- Rotated short-circuit `b1 && b2` guard: tests `g1`; if `false` branches to
    loop body immediately without forcing `g2`. -/
def evalAndSC (g1 : GuardEval) (g2 : Unit → GuardEval) : GuardEval :=
  match g1 with
  | .ok false => .ok false
  | .ok true => g2 ()
  | .oob => .oob

/-- Eager (buggy) `b1 || b2` evaluation that forces `g2` even when `g1 = true`. -/
def evalOrEager (g1 : GuardEval) (g2 : Unit → GuardEval) : GuardEval :=
  match g1, g2 () with
  | .oob, _ => .oob
  | _, .oob => .oob
  | .ok b1, .ok b2 => .ok (b1 || b2)

/-- Models the rotated branch decision (`true` = branch to loop body, `false` = exit). -/
def branchIfNotOr (b1 b2 : Bool) : Bool :=
  if !b1 then
    if !b2 then true else false
  else
    false

/-- Soundness 4: the two-stage rotated branch (`!b1` then `!b2`) is equivalent
    to `!(b1 || b2)`, and short-circuit `evalOrSC` / `evalAndSC` never evaluate
    `g2` on their dominating outcome (so guarded loads remain safe). -/
theorem shortCircuit_or_rotated_sound (b1 b2 : Bool) (g2 : Unit → GuardEval) :
    branchIfNotOr b1 b2 = !(b1 || b2) ∧
    evalOrSC (.ok true) g2 = .ok true ∧
    evalOrSC (.ok false) g2 = g2 () ∧
    evalAndSC (.ok false) g2 = .ok false ∧
    evalAndSC (.ok true) g2 = g2 () := by
  cases b1 <;> cases b2 <;> simp [branchIfNotOr, evalOrSC, evalAndSC]

/-- Checked read of `buf[i]` returning `.oob` when `i ≥ buf.length`. -/
def readEqGuard (buf : List Nat) (i target : Nat) : GuardEval :=
  match buf[i]? with
  | some v => .ok (v == target)
  | none => .oob

/-- Negative Counterexample 4: when `b1` is the bounds guard `i ≥ buf.length`
    (`true` at `i = 2` for `buf = [10, 20]`) and `b2` reads `buf[i] = 99`,
    short-circuit `evalOrSC` returns `.ok true` (exits safely), while eager
    evaluation reads out of bounds and faults `.oob`. -/
theorem eagerOr_reads_oob_unsound :
    let buf : List Nat := [10, 20]
    let i : Nat := 2
    let b1 : GuardEval := .ok (decide (i ≥ buf.length))
    let b2 : Unit → GuardEval := fun _ => readEqGuard buf i 99
    evalOrSC b1 b2 = .ok true ∧
    evalOrEager b1 b2 = .oob ∧
    evalOrEager b1 b2 ≠ evalOrSC b1 b2 := by
  decide

/-! ## A loop that is written in place of its call calls nothing (`xlNE`, `xlAS`)

An expression is a node with an operation, up to three operands and the next expression of an
argument list. Operations below 6 are names and literals: they have no operands. 6 is a call. -/

inductive Expr
  | none
  | node (op : Nat) (a b c next : Expr)

/-- There is a call in the expression or in one behind it. -/
def Calls : Expr → Prop
  | .none => False
  | .node op a b c next => op = 6 ∨ (6 < op ∧ (Calls a ∨ Calls b ∨ Calls c)) ∨ Calls next

/-- `xlNE`. -/
def noCall : Expr → Bool
  | .none => true
  | .node op a b c next => (decide (op < 6) || (decide (op ≠ 6) && noCall a && noCall b && noCall c)) && noCall next

theorem noCall_iff (e : Expr) : noCall e = true ↔ ¬Calls e := by
  induction e with
  | none => simp [noCall, Calls]
  | node op a b c next ha hb hc hn =>
    simp only [noCall, Calls, Bool.and_eq_true, Bool.or_eq_true, decide_eq_true_eq, ha, hb, hc, hn, not_or, not_and]
    constructor
    · rintro ⟨h | ⟨⟨⟨h, x⟩, y⟩, z⟩, n⟩
      · exact ⟨by omega, fun g => by omega, n⟩
      · exact ⟨h, fun _ => ⟨x, y, z⟩, n⟩
    · rintro ⟨h, k, n⟩
      refine ⟨?_, n⟩
      by_cases g : op < 6
      · exact Or.inl g
      · obtain ⟨x, y, z⟩ := k (by omega)
        exact Or.inr ⟨⟨⟨h, x⟩, y⟩, z⟩

/-- The walk that ended at a name or a literal. -/
def noCallUntilName : Expr → Bool
  | .none => true
  | .node op a b c next => decide (op < 6) ||
      (decide (op ≠ 6) && noCallUntilName a && noCallUntilName b && noCallUntilName c && noCallUntilName next)

/-- Negative Counterexample: the arguments `x, g()`. -/
theorem noCallUntilName_unsound : ∃ e, noCallUntilName e = true ∧ Calls e :=
  ⟨.node 5 .none .none .none (.node 6 .none .none .none .none), by decide, by simp [Calls]⟩

/-- What a call in the loop leaves: it keeps the registers that it saves, here those that the
    statement of the loop reads, and any other one may change. -/
def afterCall (saved : Nat → Bool) (callee before : Nat → BitVec 64) : Nat → BitVec 64 :=
  fun r => if saved r then before r else callee r

/-- Negative Counterexample: register 1 holds a parameter that is read only behind the loop. -/
theorem call_in_inlined_loop_unsound : ∃ (inLoop behind : Nat → Bool) (callee before : Nat → BitVec 64),
    ∃ r, behind r = true ∧ afterCall inLoop callee before r ≠ before r :=
  ⟨fun r => r = 0, fun r => r = 1, fun _ => 9, fun _ => 0, 1, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``sib_scale8_shl_eq_mul,
    ``sib_scale8_trunc32_unsound,
    ``bufferWord_sound,
    ``bufferWord_scale4_unsound,
    ``offset_once_sound,
    ``offset_twice_iff,
    ``offset_twice_unsound,
    ``kept_index_iff,
    ``kept_index_test_sound,
    ``kept_index_plain_test_unsound,
    ``kept_index_own_register_unsound,
    ``kept_index_other_slice_unsound,
    ``disp8_plus_sound,
    ``disp8_minus_sound,
    ``disp8_plus_128_unsound,
    ``disp8_minus_129_unsound,
    ``inlineLeafLoop_sound,
    ``inlineLeafLoop_alias_mut_clobbers_outer_unsound,
    ``inlineLeafLoop_early_ret_exits_outer_unsound,
    ``noCall_iff,
    ``noCallUntilName_unsound,
    ``call_in_inlined_loop_unsound,
    ``fill64_unrolled32_sound,
    ``fill64_unroll32_guard24_overwrites_unsound,
    ``shortCircuit_or_rotated_sound,
    ``eagerOr_reads_oob_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopInline: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopInline
