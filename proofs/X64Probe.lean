import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Byte-level x86-64 push/pop encoding roundtrip and xlProbe stack-balance
-- proofs for bootstrap/xloop.fire (modeled in the style of anthropics/rattle
-- x86-model). Covers all 16 GPR encodings (rax..r15).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.X64Probe

inductive StackInsn where
  | push (r : Fin 16)
  | pop  (r : Fin 16)
  deriving DecidableEq, Repr

-- Matches bootstrap/xloop.fire:
--   push: (if r>=8 then xByte(65) else 0); xByte(80 + r%8)
--   pop:  (if r>=8 then xByte(65) else 0); xByte(88 + r%8)
def encodePush (r : Fin 16) : List UInt8 :=
  if r.val < 8 then [UInt8.ofNat (0x50 + r.val)]
  else [0x41, UInt8.ofNat (0x50 + (r.val - 8))]

def encodePop (r : Fin 16) : List UInt8 :=
  if r.val < 8 then [UInt8.ofNat (0x58 + r.val)]
  else [0x41, UInt8.ofNat (0x58 + (r.val - 8))]

def decodeStackInsn (bs : List UInt8) : Option StackInsn :=
  match bs with
  | [op] =>
    if h1 : 0x50 ≤ op.toNat ∧ op.toNat < 0x58 then
      some (.push ⟨op.toNat - 0x50, by omega⟩)
    else if h2 : 0x58 ≤ op.toNat ∧ op.toNat < 0x60 then
      some (.pop ⟨op.toNat - 0x58, by omega⟩)
    else none
  | [0x41, op] =>
    if h1 : 0x50 ≤ op.toNat ∧ op.toNat < 0x58 then
      some (.push ⟨op.toNat - 0x50 + 8, by omega⟩)
    else if h2 : 0x58 ≤ op.toNat ∧ op.toNat < 0x60 then
      some (.pop ⟨op.toNat - 0x58 + 8, by omega⟩)
    else none
  | _ => none

-- Theorem 1: Every emitted push r byte sequence decodes back to push r.
theorem encodePush_decode_roundtrip :
    ∀ r : Fin 16, decodeStackInsn (encodePush r) = some (.push r) := by
  decide

-- Theorem 2: Every emitted pop r byte sequence decodes back to pop r.
theorem encodePop_decode_roundtrip :
    ∀ r : Fin 16, decodeStackInsn (encodePop r) = some (.pop r) := by
  decide

structure X64State where
  gpr : Fin 16 → BitVec 64
  rsp : BitVec 64
  mem : BitVec 64 → BitVec 64

def stepInsn (s : X64State) : StackInsn → X64State
  | .push r =>
    let sp' := s.rsp - 8#64
    { s with rsp := sp', mem := fun a => if a == sp' then s.gpr r else s.mem a }
  | .pop r =>
    let v := s.mem s.rsp
    { s with rsp := s.rsp + 8#64, gpr := fun k => if k == r then v else s.gpr k }

-- Model a probe body that overwrites only iv (leaving rsp and the saved slot intact).
def probeClobberIv (iv : Fin 16) (newVal : BitVec 64) (s : X64State) : X64State :=
  { s with gpr := fun k => if k == iv then newVal else s.gpr k }

def execPushProbePop (iv : Fin 16) (newVal : BitVec 64) (s : X64State) : X64State :=
  let s1 := stepInsn s (.push iv)
  let s2 := probeClobberIv iv newVal s1
  stepInsn s2 (.pop iv)

-- Theorem 3: xlProbe pass path (push iv; probe; pop iv) restores rsp, gpr iv,
-- and leaves the caller's return address slot at mem s.rsp untouched.
theorem xlProbe_pass_restores_rsp_and_iv (iv : Fin 16) (newVal : BitVec 64) (s : X64State) :
    let s' := execPushProbePop iv newVal s
    s'.rsp = s.rsp ∧ s'.gpr iv = s.gpr iv ∧ s'.mem s.rsp = s.mem s.rsp := by
  simp only [execPushProbePop, stepInsn, probeClobberIv, beq_self_eq_true, ↓reduceIte]
  refine ⟨by bv_omega, ?_, ?_⟩
  · simp
  · have hne : (s.rsp == s.rsp - 8#64) = false := by
      simp only [beq_eq_false_iff_ne]
      bv_omega
    simp [hne]

-- Theorem 4: xlProbe failure fallback (xlHN(248)) with the emitted pop iv
-- restores rsp, gpr iv, and the caller's return address slot before xlRt.
theorem xlProbe_fail_with_pop_restores_rsp_and_iv (iv : Fin 16) (limMinus1 : BitVec 64) (s : X64State) :
    let s' := execPushProbePop iv limMinus1 s
    s'.rsp = s.rsp ∧ s'.gpr iv = s.gpr iv ∧ s'.mem s.rsp = s.mem s.rsp :=
  xlProbe_pass_restores_rsp_and_iv iv limMinus1 s

-- Negative Counterexample 5 (axpy2 macos-x64 SIGSEGV): omitting pop iv on the
-- xlHN(248) failure branch leaves rsp shifted by -8 and iv clobbered to lim-1.
theorem xlProbe_missing_pop_corrupts_rsp_and_iv (iv : Fin 16) (limMinus1 : BitVec 64) (s : X64State)
    (hdiff : limMinus1 ≠ s.gpr iv) :
    let sBad := probeClobberIv iv limMinus1 (stepInsn s (.push iv))
    sBad.rsp ≠ s.rsp ∧ sBad.gpr iv ≠ s.gpr iv := by
  simp only [probeClobberIv, stepInsn, beq_self_eq_true, ↓reduceIte]
  exact ⟨by bv_omega, hdiff⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``encodePush_decode_roundtrip,
    ``encodePop_decode_roundtrip,
    ``xlProbe_pass_restores_rsp_and_iv,
    ``xlProbe_fail_with_pop_restores_rsp_and_iv,
    ``xlProbe_missing_pop_corrupts_rsp_and_iv
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.X64Probe: audited {thms.length} theorems"

run_cmd auditAll

end Fire.X64Probe
