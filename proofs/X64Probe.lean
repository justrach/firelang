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

-- Theorem 6 (xgenerate.fire xInvoke): Nat (`mpz_t`) result slots are strictly
-- in [4096, 16384); callee-saved GPR let-homes (`>= 16384`) are not Nat slots,
-- so call arguments start at ABI index 0 and every argument slot is preserved.
def isNatSlotFixed (dst : Nat) : Bool := 4096 ≤ dst && dst < 16384
def isNatSlotBuggy (dst : Nat) : Bool := 4096 ≤ dst

def callArgSlot (natFn : Nat → Bool) (dst : Nat) (args : List Nat) (abiIdx : Nat) : Option Nat :=
  if natFn dst then
    if abiIdx = 0 then some dst else args[abiIdx - 1]?
  else args[abiIdx]?

theorem xInvoke_gprHome_not_nat_sound (dst : Nat) (args : List Nat) (i : Nat)
    (h : dst ≥ 16384) :
    isNatSlotFixed dst = false ∧ callArgSlot isNatSlotFixed dst args i = args[i]? := by
  have hf : isNatSlotFixed dst = false := by
    simp only [isNatSlotFixed, Bool.and_eq_false_iff, decide_eq_false_iff_not]
    right
    omega
  refine ⟨hf, ?_⟩
  simp [callArgSlot, hf]

-- Negative Counterexample 7 (ubuntu-latest files.fire SIGSEGV): treating
-- `dst = 16384 + 3` (%rbx) as a Nat slot passes the GPR home as ABI arg 0
-- and shifts real arg 0 to ABI arg 1.
theorem xInvoke_gprHome_as_nat_unsound :
    let dst := 16384 + 3
    let args := [100, 200, 300]
    callArgSlot isNatSlotBuggy dst args 0 ≠ args[0]? ∧
    callArgSlot isNatSlotBuggy dst args 1 = args[0]? := by
  decide

-- Theorem 8 (xloop.fire xlProbe/xlEH): for `i >= stop || i >= len`, probing
-- `stop > 0 ∧ stop - 1 < len` ensures every iteration `i < stop` satisfies
-- `i < len`, so eliding the `i >= len` check inside the fast loop is sound.
theorem xlProbe_or_bounds_sound (stop len i : Nat)
    (hpos : stop > 0) (hprobe : stop - 1 < len) (hi : i < stop) :
    i < len := by
  omega

-- Negative Counterexample 9 (byteFind xlProbe skipping second disjunct):
-- without probing `stop - 1 < len`, `i = 10` passes `i < stop` (10 < 100)
-- while violating `i < len` (10 < 10).
theorem xlProbe_skip_second_bound_unsound :
    ∃ (len stop i : Nat), i < stop ∧ ¬ (i < len) :=
  ⟨10, 100, 10, by omega⟩

/-! ## Which guards one probe may decide (xloop.fire xlFx/xlFv/xlNd/xlMn/xlCap)

`Exp` is the left side xlNd accepts: literals, the loop counter, parameters
every self-tail passes through, `+` and `*`. All arithmetic wraps, as emitted. -/

inductive Exp where
  | lit (v : Nat)
  | ctr
  | par (k : Nat)
  | add (a b : Exp)
  | mul (a b : Exp)

def Exp.eval (i : BitVec 64) (p : Nat → BitVec 64) : Exp → BitVec 64
  | .lit v => BitVec.ofNat 64 v
  | .ctr => i
  | .par k => p k
  | .add a b => a.eval i p + b.eval i p
  | .mul a b => a.eval i p * b.eval i p

def probeCap : Nat := 17592186044416          -- 2^44, tested by xlCap
def boundCap : Nat := 4611686018427387904     -- 2^62

-- Mirrors xlNd: 0 rejects the guard, anything else bounds its left side.
def Exp.bound : Exp → Nat
  | .lit v => if v = 0 then 1 else if v < boundCap then v else 0
  | .ctr | .par _ => probeCap
  | .add a b => if b.bound = 0 ∨ a.bound = 0 then 0 else
      if a.bound + b.bound > boundCap then 0 else a.bound + b.bound
  | .mul a b => if b.bound = 0 ∨ a.bound = 0 then 0 else
      if a.bound > boundCap / b.bound then 0 else a.bound * b.bound

-- Theorem 10: an accepted left side never exceeds its bound, so it never wraps.
theorem xlNd_bound_sound (e : Exp) (i : BitVec 64) (p : Nat → BitVec 64)
    (hi : i.toNat ≤ probeCap) (hp : ∀ k, (p k).toNat ≤ probeCap) (h : e.bound ≠ 0) :
    (e.eval i p).toNat ≤ e.bound ∧ e.bound ≤ boundCap := by
  induction e with
  | lit v =>
    simp only [Exp.bound, Exp.eval, boundCap, BitVec.toNat_ofNat] at h ⊢
    by_cases h0 : v = 0
    · simp [h0]
    · by_cases h1 : v < 4611686018427387904
      · simp only [h0, h1, ↓reduceIte]; omega
      · simp [h0, h1] at h
  | ctr => exact ⟨hi, by simp [Exp.bound, probeCap, boundCap]⟩
  | par k => exact ⟨hp k, by simp [Exp.bound, probeCap, boundCap]⟩
  | add a b iha ihb =>
    simp only [Exp.bound] at h ⊢
    split at h; · exact absurd rfl h
    split at h; · exact absurd rfl h
    rename_i h0 h1
    have ha := iha (by omega)
    have hb := ihb (by omega)
    simp only [h0, h1, ↓reduceIte, Exp.eval, BitVec.toNat_add]
    simp only [boundCap] at *
    omega
  | mul a b iha ihb =>
    simp only [Exp.bound] at h ⊢
    split at h; · exact absurd rfl h
    split at h; · exact absurd rfl h
    rename_i h0 h1
    have ha := iha (by omega)
    have hb := ihb (by omega)
    have hm := Nat.mul_le_mul ha.1 hb.1
    have hc : a.bound * b.bound ≤ boundCap :=
      Nat.le_trans (Nat.mul_le_mul_right _ (Nat.le_of_not_lt h1)) (Nat.div_mul_le_self _ _)
    simp only [h0, h1, ↓reduceIte, Exp.eval, BitVec.toNat_mul]
    refine ⟨?_, hc⟩
    exact Nat.le_trans (Nat.mod_le _ _) hm

-- Theorem 11: an accepted left side never shrinks as the counter grows.
theorem xlNd_monotone (e : Exp) (i m : BitVec 64) (p : Nat → BitVec 64)
    (him : i.toNat ≤ m.toNat) (hm : m.toNat ≤ probeCap)
    (hp : ∀ k, (p k).toNat ≤ probeCap) (h : e.bound ≠ 0) :
    (e.eval i p).toNat ≤ (e.eval m p).toNat := by
  have hi := Nat.le_trans him hm
  induction e with
  | lit v => exact Nat.le_refl _
  | ctr => exact him
  | par k => exact Nat.le_refl _
  | add a b iha ihb =>
    have hs := (xlNd_bound_sound (.add a b) m p hm hp h).2
    simp only [Exp.bound] at h hs
    split at h; · exact absurd rfl h
    split at h; · exact absurd rfl h
    rename_i h0 h1
    simp only [h0, h1, ↓reduceIte] at hs
    have a1 := iha (by omega)
    have b1 := ihb (by omega)
    have ai := (xlNd_bound_sound a i p hi hp (by omega)).1
    have bi := (xlNd_bound_sound b i p hi hp (by omega)).1
    have am := (xlNd_bound_sound a m p hm hp (by omega)).1
    have bm := (xlNd_bound_sound b m p hm hp (by omega)).1
    simp only [Exp.eval, BitVec.toNat_add]
    simp only [boundCap] at *
    omega
  | mul a b iha ihb =>
    have hs := (xlNd_bound_sound (.mul a b) m p hm hp h).2
    simp only [Exp.bound] at h hs
    split at h; · exact absurd rfl h
    split at h; · exact absurd rfl h
    rename_i h0 h1
    simp only [h0, h1, ↓reduceIte] at hs
    have ab1 := Nat.mul_le_mul (iha (by omega)) (ihb (by omega))
    have am := Nat.mul_le_mul (xlNd_bound_sound a m p hm hp (by omega)).1
      (xlNd_bound_sound b m p hm hp (by omega)).1
    simp only [boundCap] at hs
    simp only [Exp.eval, BitVec.toNat_mul]
    rw [Nat.mod_eq_of_lt (by omega), Nat.mod_eq_of_lt (by omega)]
    exact ab1

-- Theorem 12 (xlMn/xlHG/xlEH/xlWB): when the right side `r` is the same in every
-- iteration, a guard found false at the largest counter `m` is false for all
-- smaller ones. `<` and `<=` are accepted with the two sides exchanged.
theorem xlMn_one_probe_sound (e : Exp) (m r : BitVec 64) (p : Nat → BitVec 64)
    (hm : m.toNat ≤ probeCap) (hp : ∀ k, (p k).toNat ≤ probeCap) (h : e.bound ≠ 0) :
    (¬ e.eval m p > r → ∀ i : BitVec 64, i ≤ m → ¬ e.eval i p > r) ∧
    (¬ e.eval m p ≥ r → ∀ i : BitVec 64, i ≤ m → ¬ e.eval i p ≥ r) := by
  constructor <;> intro hf i hi <;>
    (have hmono := xlNd_monotone e i m p hi hm hp h
     simp only [GT.gt, GE.ge, BitVec.lt_def, BitVec.le_def] at *
     omega)

-- Negative Counterexample 13: a guard on a value the loop changes (`acc > 5`,
-- where the body adds 3) is false when probed and true two iterations later.
theorem xlProbe_varying_left_unsound :
    ∃ acc : Nat → Nat, (∀ n, acc (n + 1) = acc n + 3) ∧ ¬ acc 0 > 5 ∧ acc 2 > 5 :=
  ⟨fun n => 3 * n, fun _ => rfl, by decide, by decide⟩

-- Negative Counterexample 14: `7 - i > 5` is false at the largest counter only.
theorem xlProbe_decreasing_left_unsound :
    ∃ m i : BitVec 64, i ≤ m ∧ ¬ 7#64 - m > 5#64 ∧ 7#64 - i > 5#64 :=
  ⟨7#64, 0#64, by decide⟩

-- Negative Counterexample 15: without the 2^44 test `i + k` wraps at the probe,
-- so `i + k > r` is false there and true (out of bounds) before it.
theorem xlProbe_wrap_without_cap_unsound :
    ∃ m i k r : BitVec 64, i ≤ m ∧ ¬ m + k > r ∧ i + k > r :=
  ⟨18446744073709551614#64, 13#64, 8#64, 20#64, by decide⟩

/-! ## Where the fast loop leaves (xloop.fire xlEmit)

`lead` is a guard written before the header `i >= stop`. -/

def slowLoop {σ β : Type} (lead : Nat → σ → Bool) (onLead onStop : Nat → σ → β)
    (body : Nat → σ → σ) (stop : Nat) : Nat → Nat → σ → Option β
  | 0, _, _ => none
  | n + 1, i, s =>
    if lead i s then some (onLead i s)
    else if i ≥ stop then some (onStop i s)
    else slowLoop lead onLead onStop body stop n (i + 1) (body i s)

def fastLoop {σ : Type} (body : Nat → σ → σ) : Nat → Nat → σ → σ
  | 0, _, s => s
  | n + 1, i, s => fastLoop body n (i + 1) (body i s)

-- Theorem 16: once the probe rules `lead` out for every counter below `stop`,
-- running the bare body and then entering the slow loop at its first guard is
-- the original loop.
theorem fastLoop_reenter_slow_sound {σ β : Type} (lead : Nat → σ → Bool)
    (onLead onStop : Nat → σ → β) (body : Nat → σ → σ) (stop : Nat)
    (hprobe : ∀ i s, i < stop → lead i s = false) (n k i : Nat) (s : σ) (hk : i + k ≤ stop) :
    slowLoop lead onLead onStop body stop (n + k) i s =
      slowLoop lead onLead onStop body stop n (i + k) (fastLoop body k i s) := by
  induction k generalizing i s with
  | zero => rfl
  | succ k ih =>
    have hi : ¬ i ≥ stop := by omega
    rw [← Nat.add_assoc, slowLoop, hprobe i s (by omega)]
    simp only [Bool.false_eq_true, ↓reduceIte, hi]
    rw [ih (i + 1) (body i s) (by omega), fastLoop]
    congr 1
    omega

-- Negative Counterexample 17: `if i + 3 > 10 then A else if i >= 8 then B`. The
-- probe at 7 passes, but at 8 the first guard holds: leaving with B is wrong.
theorem fastLoop_exit_at_header_unsound :
    let lead := fun (i : Nat) (_ : Unit) => decide (i + 3 > 10)
    (∀ i s, i < 8 → lead i s = false) ∧
    slowLoop lead (fun _ _ => 'A') (fun _ _ => 'B') (fun _ s => s) 8 20 0 () = some 'A' := by
  refine ⟨?_, by decide⟩
  intro i _ hi
  simp only [decide_eq_false_iff_not]
  omega

-- Theorem 18 (xlBumpC/xlBumpScale): when the self-tail passes `p + 1` for `p`,
-- adding `k` keeps a register holding `p * k` correct.
theorem xlBump_same_param_sound (p k : BitVec 64) : (p + 1#64) * k = p * k + k := by
  rw [BitVec.add_mul, BitVec.one_mul]

-- Negative Counterexample 19: `p` receives `i + 1` for another parameter `i`.
theorem xlBump_other_param_unsound :
    ∃ p i k : BitVec 64, (i + 1#64) * k ≠ p * k + k :=
  ⟨0#64, 1#64, 1#64, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``encodePush_decode_roundtrip,
    ``encodePop_decode_roundtrip,
    ``xlProbe_pass_restores_rsp_and_iv,
    ``xlProbe_fail_with_pop_restores_rsp_and_iv,
    ``xlProbe_missing_pop_corrupts_rsp_and_iv,
    ``xInvoke_gprHome_not_nat_sound,
    ``xInvoke_gprHome_as_nat_unsound,
    ``xlProbe_or_bounds_sound,
    ``xlProbe_skip_second_bound_unsound,
    ``xlNd_bound_sound,
    ``xlNd_monotone,
    ``xlMn_one_probe_sound,
    ``xlProbe_varying_left_unsound,
    ``xlProbe_decreasing_left_unsound,
    ``xlProbe_wrap_without_cap_unsound,
    ``fastLoop_reenter_slow_sound,
    ``fastLoop_exit_at_header_unsound,
    ``xlBump_same_param_sound,
    ``xlBump_other_param_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.X64Probe: audited {thms.length} theorems"

run_cmd auditAll

end Fire.X64Probe
