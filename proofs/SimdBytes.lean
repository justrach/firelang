import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level Lean 4 soundness theorems and negative counterexamples for
-- cross-OS SIMD byte/word kernels:
--   * bootstrap/xbytes.fire (x86-64 SSE2 byteFind, byteFindEither, byteFind2 with and
--     without a mask, byteEqual)
--   * bootstrap/xbytesum.fire (Win64 XMM0..XMM5 volatile-only safety)
--   * bootstrap/neon_bytes.fire (ARM64 NEON 16-lane byte scans / equality)
--   * bootstrap/neon.fire (ARM64 NEON 2-lane u64 fill: neonWordFill64)
--
-- Scope: model-level proofs of the mathematical loop invariants, width/bounds
-- guards, and ABI scratch-register constraints. They do NOT prove end-to-end
-- machine-code refinement of bootstrap/*.fire (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.SimdBytes

/-- First offset in `[start, start + fuel)` where `pred k = true`, or `none`. -/
def firstHitFrom (pred : Nat → Bool) (start : Nat) : Nat → Option Nat
  | 0 => none
  | fuel + 1 =>
    if pred start then some start
    else firstHitFrom pred (start + 1) fuel

def firstHit16 (pred : Nat → Bool) : Option Nat :=
  firstHitFrom pred 0 16

/-- 16-bit lane mask matching x86-64 `pmovmskb` (and narrowed ARM64 lane mask). -/
def maskAux (pred : Nat → Bool) : Nat → Nat
  | 0 => 0
  | k + 1 => maskAux pred k ||| (if pred k then 2 ^ k else 0)

def mask16 (pred : Nat → Bool) : Nat :=
  maskAux pred 16

private theorem maskAux_testBit (pred : Nat → Bool) (n j : Nat) :
    (maskAux pred n).testBit j = (decide (j < n) && pred j) := by
  induction n with
  | zero => simp [maskAux]
  | succ k ih =>
    simp only [maskAux, Nat.testBit_or, ih]
    by_cases hj : j = k
    · subst hj
      by_cases hp : pred j = true
      · simp [hp, Nat.testBit_two_pow_self]
      · have hpf : pred j = false := by cases h : pred j <;> simp_all
        simp [hpf]
    · have hpow : (if pred k = true then 2 ^ k else 0).testBit j = false := by
        split
        · rw [Nat.testBit_two_pow]; simp [Ne.symm hj]
        · simp
      rw [hpow, Bool.or_false]
      by_cases hlt : j < k
      · have hlt' : j < k + 1 := by omega
        simp [hlt, hlt']
      · have hge : ¬ (j < k + 1) := by omega
        simp [hlt, hge]

theorem mask16_testBit (pred : Nat → Bool) (j : Nat) :
    (mask16 pred).testBit j = (decide (j < 16) && pred j) :=
  maskAux_testBit pred 16 j

theorem mask16_eq_zero_iff (pred : Nat → Bool) :
    mask16 pred = 0 ↔ ∀ k, k < 16 → pred k = false := by
  constructor
  · intro h0 k hk
    have htb := congrArg (fun x => x.testBit k) h0
    rw [mask16_testBit, Nat.zero_testBit] at htb
    simpa [hk] using htb
  · intro hall
    apply Nat.eq_of_testBit_eq
    intro j
    rw [mask16_testBit, Nat.zero_testBit]
    by_cases hj : j < 16
    · simp [hj, hall j hj]
    · simp [hj]

theorem mask16_or (p q : Nat → Bool) :
    (mask16 p ||| mask16 q) = mask16 (fun k => p k || q k) := by
  apply Nat.eq_of_testBit_eq
  intro j
  rw [Nat.testBit_or, mask16_testBit, mask16_testBit, mask16_testBit]
  by_cases hj : j < 16
  · simp [hj]
  · simp [hj]

private theorem testBit_0xFFFF_lt16 :
    ∀ k : Fin 16, (0xFFFF : Nat).testBit k.val = true := by
  decide

private theorem testBit_0xFFFF_ge16 (j : Nat) (hj : 16 ≤ j) :
    (0xFFFF : Nat).testBit j = false := by
  have hlt : (0xFFFF : Nat) < 2 ^ j := by
    have h16 : (0xFFFF : Nat) < 2 ^ 16 := by decide
    have hpow : 2 ^ 16 ≤ 2 ^ j := Nat.pow_le_pow_right (by decide) hj
    omega
  rw [Nat.testBit, Nat.shiftRight_eq_div_pow, Nat.div_eq_of_lt hlt]
  simp

theorem mask16_all_ones_iff (pred : Nat → Bool) :
    mask16 pred = 0xFFFF ↔ ∀ k, k < 16 → pred k = true := by
  constructor
  · intro hfull k hk
    have htb := congrArg (fun x => x.testBit k) hfull
    rw [mask16_testBit, testBit_0xFFFF_lt16 ⟨k, hk⟩] at htb
    simpa [hk] using htb
  · intro hall
    apply Nat.eq_of_testBit_eq
    intro j
    rw [mask16_testBit]
    by_cases hj : j < 16
    · simp [hj, hall j hj, testBit_0xFFFF_lt16 ⟨j, hj⟩]
    · simp [hj, testBit_0xFFFF_ge16 j (by omega)]

/-- Least set bit in `[start, start + fuel)` of a 16-bit mask (models `tzcnt`/`bsf`). -/
def ctzFrom (m start : Nat) : Nat → Option Nat
  | 0 => none
  | fuel + 1 =>
    if m.testBit start then some start
    else ctzFrom m (start + 1) fuel

def ctz16 (m : Nat) : Option Nat :=
  ctzFrom m 0 16

theorem ctzFrom_mask16 (pred : Nat → Bool) (start fuel : Nat)
    (hbound : start + fuel ≤ 16) :
    ctzFrom (mask16 pred) start fuel = firstHitFrom pred start fuel := by
  induction fuel generalizing start with
  | zero => rfl
  | succ k ih =>
    have hs : start < 16 := by omega
    simp only [ctzFrom, firstHitFrom, mask16_testBit, hs, decide_true, Bool.true_and]
    split
    · rfl
    · exact ih (start + 1) (by omega)

theorem ctz16_mask16 (pred : Nat → Bool) :
    ctz16 (mask16 pred) = firstHit16 pred :=
  ctzFrom_mask16 pred 0 16 (by omega)

private theorem firstHitFrom_eq_none_iff (pred : Nat → Bool) (start fuel : Nat) :
    firstHitFrom pred start fuel = none ↔
      ∀ k, start ≤ k → k < start + fuel → pred k = false := by
  induction fuel generalizing start with
  | zero =>
    simp [firstHitFrom]
    omega
  | succ f ih =>
    simp only [firstHitFrom]
    by_cases hp : pred start = true
    · simp only [hp, ↓reduceIte, reduceCtorEq, false_iff]
      intro hall
      have hcontra := hall start (Nat.le_refl start) (by omega)
      rw [hp] at hcontra
      cases hcontra
    · have hpf : pred start = false := by cases h : pred start <;> simp_all
      simp only [hpf, Bool.false_eq_true, ↓reduceIte]
      rw [ih (start + 1)]
      constructor
      · intro hall k hsk hk
        by_cases heq : k = start
        · subst heq; exact hpf
        · exact hall k (by omega) (by omega)
      · intro hall k hsk hk
        exact hall k (by omega) (by omega)

theorem ctz16_mask16_eq_none_iff (pred : Nat → Bool) :
    ctz16 (mask16 pred) = none ↔ mask16 pred = 0 := by
  rw [ctz16_mask16, firstHit16, firstHitFrom_eq_none_iff, mask16_eq_zero_iff]
  simp

private theorem uint8_eq_ofNat_iff (b : UInt8) (target : Nat) (ht : target < 256) :
    (b == UInt8.ofNat target) = (b.toNat == target) := by
  have hto : (UInt8.ofNat target).toNat = target := by
    simp [UInt8.toNat_ofNat', Nat.mod_eq_of_lt ht]
  cases h : (b.toNat == target)
  · have hne : b.toNat ≠ target := by simpa using h
    have hbne : b ≠ UInt8.ofNat target := by
      intro heq; apply hne; rw [heq, hto]
    exact beq_eq_false_iff_ne.mpr hbne
  · have heq : b.toNat = target := eq_of_beq h
    have hbeq : b = UInt8.ofNat target := UInt8.toNat_inj.mp (by rw [hto, heq])
    exact beq_iff_eq.mpr hbeq

/-- Structurally recursive scalar scan over `fuel` bytes starting at `i`. -/
def scalarFindFuel (pred : Nat → Bool) (stop i : Nat) : Nat → Nat
  | 0 => stop
  | fuel + 1 =>
    if pred i then i
    else scalarFindFuel pred stop (i + 1) fuel

def scalarFindOptFuel (pred : Nat → Bool) (i : Nat) : Nat → Option Nat
  | 0 => none
  | fuel + 1 =>
    if pred i then some i
    else scalarFindOptFuel pred (i + 1) fuel

private theorem scalarFindFuel_split_chunk (pred : Nat → Bool) (stop i rem k : Nat) :
    (match firstHitFrom (fun off => pred (i + off)) 0 k with
     | some off => i + off
     | none     => scalarFindFuel pred stop (i + k) rem) =
      scalarFindFuel pred stop i (k + rem) := by
  have aux : ∀ s m,
      (match firstHitFrom (fun off => pred (i + off)) s m with
       | some off => i + off
       | none     => scalarFindFuel pred stop (i + s + m) rem) =
        scalarFindFuel pred stop (i + s) (m + rem) := by
    intro s m
    induction m generalizing s with
    | zero => simp [firstHitFrom]
    | succ f ih =>
      have hadd : f + 1 + rem = (f + rem) + 1 := by omega
      rw [hadd, firstHitFrom, scalarFindFuel]
      by_cases hm : pred (i + s) = true
      · simp [hm]
      · have hmf : pred (i + s) = false := by cases h : pred (i + s) <;> simp_all
        simp only [hmf, Bool.false_eq_true, ↓reduceIte]
        have h1 : i + (s + 1) = i + s + 1 := by omega
        have h2 : i + s + 1 + f = i + s + (f + 1) := by omega
        have hrec := ih (s + 1)
        rw [h1, h2] at hrec
        exact hrec
  simpa using aux 0 k

private theorem scalarFindFuel_spec (pred : Nat → Bool) (stop i fuel : Nat) :
    scalarFindFuel pred stop i fuel = stop ∨
      (i ≤ scalarFindFuel pred stop i fuel ∧
       scalarFindFuel pred stop i fuel < i + fuel ∧
       pred (scalarFindFuel pred stop i fuel) = true) := by
  induction fuel generalizing i with
  | zero => left; rfl
  | succ f ih =>
    simp only [scalarFindFuel]
    by_cases hm : pred i = true
    · right
      rw [show (if pred i = true then i else scalarFindFuel pred stop (i + 1) f) = i by
        simp [hm]]
      exact ⟨Nat.le_refl i, by omega, hm⟩
    · have hmf : pred i = false := by cases h : pred i <;> simp_all
      rw [show (if pred i = true then i else scalarFindFuel pred stop (i + 1) f) =
          scalarFindFuel pred stop (i + 1) f by simp [hmf]]
      rcases ih (i + 1) with hstop | ⟨hle, hlt, hpred⟩
      · left; exact hstop
      · right; exact ⟨by omega, by omega, hpred⟩

/-- Scalar reference `byteFind(buf, i, stop, target)` over `[i, min stop len)`. -/
def scalarByteFind (buf : Nat → UInt8) (len stop target i : Nat) : Nat :=
  scalarFindFuel (fun j => (buf j).toNat == target) stop i (min stop len - i)

/-- Scalar `byteFind` returning `some idx` on match or `none` on miss. -/
def scalarByteFindOpt (buf : Nat → UInt8) (len stop target i : Nat) : Option Nat :=
  scalarFindOptFuel (fun j => (buf j).toNat == target) i (min stop len - i)

/-- 16-lane SIMD `byteFind` stepping `chunks` full 16-byte vectors then `tail`. -/
def simdFind16Chunks (buf : Nat → UInt8) (stop target i tail : Nat) : Nat → Nat
  | 0 => scalarFindFuel (fun j => (buf j).toNat == target) stop i tail
  | c + 1 =>
    let m := mask16 (fun k => buf (i + k) == UInt8.ofNat target)
    match ctz16 m with
    | some k => i + k
    | none   => simdFind16Chunks buf stop target (i + 16) tail c

/-- 16-lane SIMD `byteFind` with `target < 256` and clamped `i + 16 ≤ min stop len`. -/
def simdFind16 (buf : Nat → UInt8) (len stop target i : Nat) : Nat :=
  if target < 256 then
    let fuel := min stop len - i
    simdFind16Chunks buf stop target i (fuel % 16) (fuel / 16)
  else
    scalarByteFind buf len stop target i

private theorem simdFind16Chunks_eq_scalar (buf : Nat → UInt8)
    (stop target i tail chunks : Nat) (ht : target < 256) :
    simdFind16Chunks buf stop target i tail chunks =
      scalarFindFuel (fun j => (buf j).toNat == target) stop i (16 * chunks + tail) := by
  induction chunks generalizing i with
  | zero => simp [simdFind16Chunks]
  | succ c ih =>
    simp only [simdFind16Chunks]
    have hmask : mask16 (fun k => buf (i + k) == UInt8.ofNat target) =
        mask16 (fun k => (buf (i + k)).toNat == target) := by
      apply Nat.eq_of_testBit_eq
      intro j
      rw [mask16_testBit, mask16_testBit]
      by_cases hj : j < 16
      · simp [hj, uint8_eq_ofNat_iff (buf (i + j)) target ht]
      · simp [hj]
    rw [hmask, ctz16_mask16, firstHit16]
    have hsplit := scalarFindFuel_split_chunk
      (fun j => (buf j).toNat == target) stop i (16 * c + tail) 16
    have hsum : 16 + (16 * c + tail) = 16 * (c + 1) + tail := by omega
    rw [hsum] at hsplit
    cases hhit : firstHitFrom (fun off => (buf (i + off)).toNat == target) 0 16 with
    | some k =>
      simp only [hhit] at hsplit ⊢
      exact hsplit
    | none =>
      simp only [hhit] at hsplit ⊢
      rw [ih (i + 16)]
      exact hsplit

/-- Soundness 1: 16-lane byte scan (`i + 16 ≤ min stop len`) + scalar tail equals
    scalar `byteFind`, never reads at or past `len`, and never returns a hit `≥ stop`. -/
theorem simdFind16_sound (buf : Nat → UInt8) (len stop target i : Nat) :
    simdFind16 buf len stop target i = scalarByteFind buf len stop target i ∧
    (∀ k, i + 16 ≤ min stop len → k < 16 → i + k < len ∧ i + k < stop) ∧
    (∀ r, simdFind16 buf len stop target i = r →
      r = stop ∨ (i ≤ r ∧ r < min stop len ∧ (buf r).toNat = target)) := by
  have heq : simdFind16 buf len stop target i = scalarByteFind buf len stop target i := by
    unfold simdFind16 scalarByteFind
    split
    · rename_i ht
      rw [simdFind16Chunks_eq_scalar buf stop target i _ _ ht]
      have hdm : 16 * ((min stop len - i) / 16) + (min stop len - i) % 16 = min stop len - i :=
        Nat.div_add_mod (min stop len - i) 16
      rw [hdm]
    · rfl
  refine ⟨heq, fun k hc hk => by omega, ?_⟩
  intro r hr
  rw [heq, scalarByteFind] at hr
  subst hr
  rcases scalarFindFuel_spec (fun j => (buf j).toNat == target) stop i (min stop len - i)
    with hstop | ⟨hle, hlt, hpred⟩
  · left; exact hstop
  · right
    refine ⟨hle, by omega, eq_of_beq hpred⟩

/-- Scalar reference `byteFindEither(buf, i, stop, b0, b1)`. -/
def scalarByteFindEither (buf : Nat → UInt8) (len stop b0 b1 i : Nat) : Nat :=
  scalarFindFuel (fun j => ((buf j).toNat == b0) || ((buf j).toNat == b1))
    stop i (min stop len - i)

/-- 16-lane dual-target OR-mask chunk loop. -/
def simdFindEither16Chunks (buf : Nat → UInt8) (stop b0 b1 i tail : Nat) : Nat → Nat
  | 0 => scalarFindFuel (fun j => ((buf j).toNat == b0) || ((buf j).toNat == b1)) stop i tail
  | c + 1 =>
    let m0 := mask16 (fun k => buf (i + k) == UInt8.ofNat b0)
    let m1 := mask16 (fun k => buf (i + k) == UInt8.ofNat b1)
    match ctz16 (m0 ||| m1) with
    | some k => i + k
    | none   => simdFindEither16Chunks buf stop b0 b1 (i + 16) tail c

/-- 16-lane dual-target OR-mask SIMD `byteFindEither` with `b0 < 256 ∧ b1 < 256`
    guard and clamped `i + 16 ≤ min stop len`. -/
def simdFindEither16 (buf : Nat → UInt8) (len stop b0 b1 i : Nat) : Nat :=
  if b0 < 256 ∧ b1 < 256 then
    let fuel := min stop len - i
    simdFindEither16Chunks buf stop b0 b1 i (fuel % 16) (fuel / 16)
  else
    scalarByteFindEither buf len stop b0 b1 i

private theorem simdFindEither16Chunks_eq_scalar (buf : Nat → UInt8)
    (stop b0 b1 i tail chunks : Nat) (hb0 : b0 < 256) (hb1 : b1 < 256) :
    simdFindEither16Chunks buf stop b0 b1 i tail chunks =
      scalarFindFuel (fun j => ((buf j).toNat == b0) || ((buf j).toNat == b1))
        stop i (16 * chunks + tail) := by
  induction chunks generalizing i with
  | zero => simp [simdFindEither16Chunks]
  | succ c ih =>
    simp only [simdFindEither16Chunks]
    rw [mask16_or]
    have hmask : mask16 (fun k =>
          (buf (i + k) == UInt8.ofNat b0) || (buf (i + k) == UInt8.ofNat b1)) =
        mask16 (fun k =>
          ((buf (i + k)).toNat == b0) || ((buf (i + k)).toNat == b1)) := by
      apply Nat.eq_of_testBit_eq
      intro j
      rw [mask16_testBit, mask16_testBit]
      by_cases hj : j < 16
      · simp [hj,
          uint8_eq_ofNat_iff (buf (i + j)) b0 hb0,
          uint8_eq_ofNat_iff (buf (i + j)) b1 hb1]
      · simp [hj]
    rw [hmask, ctz16_mask16, firstHit16]
    have hsplit := scalarFindFuel_split_chunk
      (fun j => ((buf j).toNat == b0) || ((buf j).toNat == b1)) stop i (16 * c + tail) 16
    have hsum : 16 + (16 * c + tail) = 16 * (c + 1) + tail := by omega
    rw [hsum] at hsplit
    cases hhit : firstHitFrom (fun off =>
        ((buf (i + off)).toNat == b0) || ((buf (i + off)).toNat == b1)) 0 16 with
    | some k =>
      simp only [hhit] at hsplit ⊢
      exact hsplit
    | none =>
      simp only [hhit] at hsplit ⊢
      rw [ih (i + 16)]
      exact hsplit

/-- Soundness 2: 16-lane dual-target OR mask + first-set-bit + scalar tail equals
    scalar `byteFindEither`, never reads `≥ len`, and never returns a hit `≥ stop`. -/
theorem simdFindEither16_sound (buf : Nat → UInt8) (len stop b0 b1 i : Nat) :
    simdFindEither16 buf len stop b0 b1 i = scalarByteFindEither buf len stop b0 b1 i := by
  unfold simdFindEither16 scalarByteFindEither
  split
  · rename_i ht
    rw [simdFindEither16Chunks_eq_scalar buf stop b0 b1 i _ _ ht.1 ht.2]
    rw [Nat.div_add_mod (min stop len - i) 16]
  · rfl

theorem mask16_and (p q : Nat → Bool) :
    (mask16 p &&& mask16 q) = mask16 (fun k => p k && q k) := by
  apply Nat.eq_of_testBit_eq
  intro j
  rw [Nat.testBit_and, mask16_testBit, mask16_testBit, mask16_testBit]
  by_cases hj : j < 16 <;> simp [hj]

/-- Scalar reference `byteFind2(buf, i, stop, d, b0, b1)`. The Fire loop ends at `i ≥ stop`, `i ≥ len` or
    `d ≥ len - i`, so it looks at `i` with `i < stop` and `i < len - d`. -/
def scalarByteFind2 (buf : Nat → UInt8) (len stop d b0 b1 i : Nat) : Nat :=
  scalarFindFuel (fun j => ((buf j).toNat == b0) && ((buf (j + d)).toNat == b1)) stop i (min stop (len - d) - i)

/-- Lanes of 16 places at once: both bytes, at distance `d`, compared modulo 256. -/
def find2Lane (buf : Nat → UInt8) (d b0 b1 i k : Nat) : Bool :=
  (buf (i + k) == UInt8.ofNat b0) && (buf (i + k + d) == UInt8.ofNat b1)

/-- An older form of `xbEF` (one block of 16, no last block): 16 places at a time while 16 are left. It stops at the first lane that is set, and the plain loop
    goes on from there with everything that is left. -/
def simdFind2 (buf : Nat → UInt8) (stop d b0 b1 i left : Nat) : Nat → Nat
  | 0 => scalarFindFuel (fun j => ((buf j).toNat == b0) && ((buf (j + d)).toNat == b1)) stop i left
  | c + 1 =>
    if 16 ≤ left then
      match ctz16 (mask16 (find2Lane buf d b0 b1 i)) with
      | some k => scalarFindFuel (fun j => ((buf j).toNat == b0) && ((buf (j + d)).toNat == b1)) stop (i + k) (left - k)
      | none   => simdFind2 buf stop d b0 b1 (i + 16) (left - 16) c
    else scalarFindFuel (fun j => ((buf j).toNat == b0) && ((buf (j + d)).toNat == b1)) stop i left

/-- Places without a match may be skipped. -/
theorem scalarFind_skip (pred : Nat → Bool) (stop i k left : Nat) (hk : k ≤ left)
    (hno : ∀ j, j < k → pred (i + j) = false) :
    scalarFindFuel pred stop i left = scalarFindFuel pred stop (i + k) (left - k) := by
  induction k generalizing i left with
  | zero => simp
  | succ n ih =>
    obtain ⟨m, rfl⟩ : ∃ m, left = m + 1 := ⟨left - 1, by omega⟩
    have h0 : pred i = false := by simpa using hno 0 (by omega)
    rw [scalarFindFuel]
    simp only [h0, Bool.false_eq_true, ↓reduceIte]
    rw [ih (i + 1) m (by omega) (fun j hj => by
      have h := hno (j + 1) (by omega)
      rwa [show i + (j + 1) = i + 1 + j by omega] at h)]
    rw [show i + 1 + n = i + (n + 1) by omega, show m + 1 - (n + 1) = m - n by omega]

private theorem firstHitFrom_some (pred : Nat → Bool) (start fuel k : Nat)
    (h : firstHitFrom pred start fuel = some k) :
    start ≤ k ∧ k < start + fuel ∧ ∀ j, start ≤ j → j < k → pred j = false := by
  induction fuel generalizing start with
  | zero => simp [firstHitFrom] at h
  | succ f ih =>
    simp only [firstHitFrom] at h
    split at h
    · obtain rfl : start = k := by simpa using h
      exact ⟨Nat.le_refl _, by omega, fun j h1 h2 => by omega⟩
    · rename_i hp
      obtain ⟨h1, h2, h3⟩ := ih (start + 1) h
      refine ⟨by omega, by omega, fun j hj hjk => ?_⟩
      by_cases he : j = start
      · subst he; simpa using hp
      · exact h3 j (by omega) hjk

/-- A place that matches sets its lane. The other way round is false for bytes of 256 and more, and not needed. -/
theorem find2Lane_of_match (buf : Nat → UInt8) (d b0 b1 i k : Nat)
    (h : find2Lane buf d b0 b1 i k = false) :
    (((buf (i + k)).toNat == b0) && ((buf (i + k + d)).toNat == b1)) = false := by
  cases hm : (((buf (i + k)).toNat == b0) && ((buf (i + k + d)).toNat == b1)) with
  | false => rfl
  | true =>
    simp only [Bool.and_eq_true, beq_iff_eq] at hm
    have h0 : buf (i + k) = UInt8.ofNat b0 := by rw [← hm.1]; simp
    have h1 : buf (i + k + d) = UInt8.ofNat b1 := by rw [← hm.2]; simp
    simp [find2Lane, h0, h1] at h

/-- Soundness 3: the vector loop in front of the plain loop changes no result, for any bytes and any distance. -/
theorem simdFind2_sound (buf : Nat → UInt8) (len stop d b0 b1 i chunks : Nat) :
    simdFind2 buf stop d b0 b1 i (min stop (len - d) - i) chunks = scalarByteFind2 buf len stop d b0 b1 i := by
  unfold scalarByteFind2
  generalize min stop (len - d) - i = left
  induction chunks generalizing i left with
  | zero => rfl
  | succ c ih =>
    rw [simdFind2]
    split
    · rename_i hl
      rw [ctz16_mask16, firstHit16]
      cases hh : firstHitFrom (find2Lane buf d b0 b1 i) 0 16 with
      | some k =>
        obtain ⟨_, hk, hno⟩ := firstHitFrom_some _ _ _ _ hh
        exact (scalarFind_skip _ stop i k left (by omega)
          (fun j hj => find2Lane_of_match buf d b0 b1 i j (hno j (by omega) hj))).symm
      | none =>
        have hno := (firstHitFrom_eq_none_iff _ _ _).1 hh
        simp only []
        rw [ih (i + 16) (left - 16)]
        exact (scalarFind_skip _ stop i 16 left hl
          (fun j hj => find2Lane_of_match buf d b0 b1 i j (hno j (by omega) (by omega)))).symm
    · rfl

/-- All 32 bytes that a step reads lie in the buffer. -/
theorem simdFind2_reads_inside (len stop d i k : Nat) (h : 16 ≤ min stop (len - d) - i) (hk : k < 16) :
    i + k < len ∧ i + k + d < len := by omega

/-- Scalar reference `byteEqual(a, aOff, b, bOff, n)`. -/
def scalarByteEqual (a b : Nat → UInt8) (aOff bOff : Nat) : Nat → Bool
  | 0 => true
  | n + 1 =>
    if a aOff != b bOff then false
    else scalarByteEqual a b (aOff + 1) (bOff + 1) n

/-- 16-lane equality chunk loop: `mask == 0xFFFF` advances by 16, else returns `false`;
    tail `< 16` uses `scalarByteEqual`. -/
def simdEqual16Chunks (a b : Nat → UInt8) (aOff bOff tail : Nat) : Nat → Bool
  | 0 => scalarByteEqual a b aOff bOff tail
  | c + 1 =>
    if mask16 (fun k => a (aOff + k) == b (bOff + k)) == 0xFFFF then
      simdEqual16Chunks a b (aOff + 16) (bOff + 16) tail c
    else false

def simdEqual16 (a b : Nat → UInt8) (aOff bOff n : Nat) : Bool :=
  simdEqual16Chunks a b aOff bOff (n % 16) (n / 16)

private theorem scalarByteEqual_iff (a b : Nat → UInt8) (aOff bOff n : Nat) :
    scalarByteEqual a b aOff bOff n = true ↔
      ∀ k, k < n → a (aOff + k) = b (bOff + k) := by
  induction n generalizing aOff bOff with
  | zero => simp [scalarByteEqual]
  | succ f ih =>
    simp only [scalarByteEqual]
    by_cases hne : (a aOff != b bOff) = true
    · simp only [hne, ↓reduceIte, Bool.false_eq_true, false_iff]
      intro hall
      have h0eq := hall 0 (by omega)
      simp only [bne_iff_ne] at hne
      apply hne
      simpa using h0eq
    · have heq : a aOff = b bOff := by
        cases h : (a aOff == b bOff)
        · exfalso; apply hne; simp [bne, h]
        · exact eq_of_beq h
      simp only [hne, Bool.false_eq_true, ↓reduceIte]
      rw [ih (aOff + 1) (bOff + 1)]
      constructor
      · intro hrest k hk
        cases k with
        | zero => simpa using heq
        | succ k' =>
          have hsub := hrest k' (by omega)
          have ha : aOff + 1 + k' = aOff + (k' + 1) := by omega
          have hb : bOff + 1 + k' = bOff + (k' + 1) := by omega
          rw [ha, hb] at hsub
          exact hsub
      · intro hall k hk
        have := hall (k + 1) (by omega)
        have ha : aOff + (k + 1) = aOff + 1 + k := by omega
        have hb : bOff + (k + 1) = bOff + 1 + k := by omega
        rw [ha, hb] at this
        exact this

private theorem simdEqual16Chunks_eq_scalar (a b : Nat → UInt8)
    (aOff bOff tail chunks : Nat) :
    simdEqual16Chunks a b aOff bOff tail chunks =
      scalarByteEqual a b aOff bOff (16 * chunks + tail) := by
  induction chunks generalizing aOff bOff with
  | zero => simp [simdEqual16Chunks]
  | succ c ih =>
    apply Bool.eq_iff_iff.mpr
    rw [scalarByteEqual_iff]
    simp only [simdEqual16Chunks]
    by_cases hfull : (mask16 (fun k => a (aOff + k) == b (bOff + k)) == 0xFFFF) = true
    · simp only [hfull, ↓reduceIte]
      have h16 : ∀ k, k < 16 → a (aOff + k) = b (bOff + k) := by
        intro k hk
        exact eq_of_beq ((mask16_all_ones_iff _).mp (eq_of_beq hfull) k hk)
      rw [ih (aOff + 16) (bOff + 16), scalarByteEqual_iff]
      constructor
      · intro hrest k hk
        by_cases hk16 : k < 16
        · exact h16 k hk16
        · have hsub := hrest (k - 16) (by omega)
          have ha : aOff + 16 + (k - 16) = aOff + k := by omega
          have hb : bOff + 16 + (k - 16) = bOff + k := by omega
          rw [ha, hb] at hsub
          exact hsub
      · intro hall k hk
        have := hall (k + 16) (by omega)
        have ha : aOff + (k + 16) = aOff + 16 + k := by omega
        have hb : bOff + (k + 16) = bOff + 16 + k := by omega
        rw [ha, hb] at this
        exact this
    · simp only [hfull, Bool.false_eq_true, ↓reduceIte, false_iff]
      intro hall
      apply hfull
      have hmask : mask16 (fun k => a (aOff + k) == b (bOff + k)) = 0xFFFF := by
        rw [mask16_all_ones_iff]
        intro k hk
        simp [hall k (by omega)]
      simp [hmask]

/-- Soundness 3: 16-lane equality (`mask == 0xFFFF` chunk step + scalar tail)
    equals `scalarByteEqual` and holds iff `∀ k < n, a (aOff + k) = b (bOff + k)`. -/
theorem simdEqual16_sound (a b : Nat → UInt8) (aOff bOff n : Nat) :
    simdEqual16 a b aOff bOff n = scalarByteEqual a b aOff bOff n ∧
    (simdEqual16 a b aOff bOff n = true ↔ ∀ k, k < n → a (aOff + k) = b (bOff + k)) := by
  have heq : simdEqual16 a b aOff bOff n = scalarByteEqual a b aOff bOff n := by
    unfold simdEqual16
    rw [simdEqual16Chunks_eq_scalar, Nat.div_add_mod n 16]
  exact ⟨heq, by rw [heq, scalarByteEqual_iff]⟩

/-- Little-endian 8-byte store (models `byteSet64(buf, off, val)`). -/
def storeU64 (mem : Nat → UInt8) (off : Nat) (val : UInt64) : Nat → UInt8 :=
  fun idx =>
    if off ≤ idx ∧ idx < off + 8 then
      UInt8.ofNat ((val.toNat >>> ((idx - off) * 8)) &&& 0xFF)
    else mem idx

/-- Structurally recursive step-8 `byteSet64` fill for `words` 8-byte slots. -/
def scalarFillWords (mem : Nat → UInt8) (off : Nat) (val : UInt64) : Nat → Nat → UInt8
  | 0 => mem
  | words + 1 => scalarFillWords (storeU64 mem off val) (off + 8) val words

/-- Scalar step-8 `byteSet64` fill over `[off, endOff)`. -/
def scalarFill64 (mem : Nat → UInt8) (off endOff : Nat) (val : UInt64) : Nat → UInt8 :=
  scalarFillWords mem off val ((endOff - off) / 8)

/-- 2-lane u64 (16-byte) store loop (`pairs` vector pairs + `tail` scalar 8-byte slots). -/
def simdFill2x64Pairs (mem : Nat → UInt8) (off : Nat) (val : UInt64) (tail : Nat) :
    Nat → Nat → UInt8
  | 0 => scalarFillWords mem off val tail
  | p + 1 =>
    let mem1 := storeU64 mem off val
    let mem2 := storeU64 mem1 (off + 8) val
    simdFill2x64Pairs mem2 (off + 16) val tail p

/-- 2-lane u64 (16-byte) store loop (`off + 16 ≤ endOff`) + scalar 8-byte tail
    (models ARM64 `neonWordFill64` `stp q0, ...` and SSE2 16-byte fill). -/
def simdFill2x64 (mem : Nat → UInt8) (off endOff : Nat) (val : UInt64) : Nat → UInt8 :=
  let words := (endOff - off) / 8
  simdFill2x64Pairs mem off val (words % 2) (words / 2)

private theorem scalarFillWords_preserves_outside (mem : Nat → UInt8) (off : Nat)
    (val : UInt64) (words idx : Nat) (h : idx < off ∨ off + words * 8 ≤ idx) :
    scalarFillWords mem off val words idx = mem idx := by
  induction words generalizing mem off with
  | zero => rfl
  | succ w ih =>
    simp only [scalarFillWords]
    rw [ih (storeU64 mem off val) (off + 8) (by omega)]
    unfold storeU64
    have hnot : ¬ (off ≤ idx ∧ idx < off + 8) := by omega
    simp [hnot]

private theorem simdFill2x64Pairs_eq_scalar (mem : Nat → UInt8) (off : Nat)
    (val : UInt64) (tail pairs : Nat) :
    simdFill2x64Pairs mem off val tail pairs =
      scalarFillWords mem off val (2 * pairs + tail) := by
  induction pairs generalizing mem off with
  | zero => simp [simdFill2x64Pairs]
  | succ p ih =>
    simp only [simdFill2x64Pairs]
    rw [ih (storeU64 (storeU64 mem off val) (off + 8) val) (off + 16)]
    have hw : 2 * (p + 1) + tail = (2 * p + tail) + 2 := by omega
    rw [hw]
    simp only [scalarFillWords]

/-- Soundness 4: 2-lane u64 (16-byte) store loop (`off + 16 ≤ endOff ∧ endOff ≤ len`)
    + scalar 8-byte tail produces the identical byte state as scalar step-8
    `byteSet64` fill and leaves `[endOff, len)` (and `[0, off)`) untouched. -/
theorem simdFill2x64_sound (mem : Nat → UInt8) (off endOff len : Nat) (val : UInt64)
    (_hend : endOff ≤ len) :
    simdFill2x64 mem off endOff val = scalarFill64 mem off endOff val ∧
    (∀ idx, endOff ≤ idx → idx < len → simdFill2x64 mem off endOff val idx = mem idx) ∧
    (∀ idx, idx < off → simdFill2x64 mem off endOff val idx = mem idx) := by
  have heq : simdFill2x64 mem off endOff val = scalarFill64 mem off endOff val := by
    unfold simdFill2x64 scalarFill64
    rw [simdFill2x64Pairs_eq_scalar, Nat.div_add_mod ((endOff - off) / 8) 2]
  refine ⟨heq, ?_, ?_⟩
  · intro idx hge _hlt
    rw [heq, scalarFill64]
    by_cases hoff : off ≤ endOff
    · exact scalarFillWords_preserves_outside mem off val ((endOff - off) / 8) idx
        (Or.inr (by omega))
    · have hz : (endOff - off) / 8 = 0 := by omega
      rw [hz, scalarFillWords]
  · intro idx hlt
    rw [heq, scalarFill64]
    exact scalarFillWords_preserves_outside mem off val ((endOff - off) / 8) idx (Or.inl hlt)

/-- Supported OS / CPU ABI targets in Fire (`rtTarget()` IDs 0..5). -/
inductive Abi where
  | macosArm64
  | linuxX64
  | win64
  | macosX64
  | linuxArm64
  | winArm64
  deriving DecidableEq, Repr

/-- Callee-saved SIMD registers (XMM6..XMM15 on Win64; v8..v15 on AAPCS64). -/
def isCalleeSavedSimd (abi : Abi) (r : Fin 16) : Bool :=
  match abi with
  | .win64 => 6 ≤ r.val
  | .linuxX64 | .macosX64 => false
  | .macosArm64 | .linuxArm64 | .winArm64 => 8 ≤ r.val

/-- Cross-OS volatile SIMD scratch budget: registers `0..5` only. -/
def isVolatileScratchSimd (r : Fin 16) : Bool :=
  r.val < 6

def applySimdWrites (regs : Fin 16 → BitVec 128) :
    List (Fin 16 × BitVec 128) → Fin 16 → BitVec 128
  | [] => regs
  | (r, v) :: rest =>
    applySimdWrites (fun k => if k == r then v else regs k) rest

/-- Soundness 5: restricting SIMD scratch writes to registers `0..5` preserves
    every Win64 nonvolatile XMM register (`6..15`) and every ARM64 callee-saved
    SIMD register (`8..15`) across macOS, Linux, and Windows ABIs. -/
theorem crossOs_volatile_simd_sound (abi : Abi) (regs : Fin 16 → BitVec 128)
    (writes : List (Fin 16 × BitVec 128))
    (hscratch : ∀ w ∈ writes, isVolatileScratchSimd w.1 = true)
    (r : Fin 16) (hsaved : isCalleeSavedSimd abi r = true) :
    applySimdWrites regs writes r = regs r := by
  induction writes generalizing regs with
  | nil => rfl
  | cons w rest ih =>
    rcases w with ⟨wr, wv⟩
    have hw : isVolatileScratchSimd wr = true := hscratch (wr, wv) (by simp)
    have hrest : ∀ u ∈ rest, isVolatileScratchSimd u.1 = true :=
      fun u hu => hscratch u (by simp [hu])
    simp only [applySimdWrites]
    rw [ih _ hrest]
    have hne : r ≠ wr := by
      intro heq
      subst heq
      cases abi <;> simp [isCalleeSavedSimd, isVolatileScratchSimd] at hsaved hw <;> omega
    simp [hne]

/-- Negative Counterexample 1: unclamped 16-byte scan without checking `i + 16 ≤ stop`
    reads at `stop = 10` (with `stop < i + 16 ≤ len`) and falsely returns `some 10`,
    violating `hit < stop`, while `scalarByteFindOpt` returns `none`. -/
def unclampedSimdFind16 (buf : Nat → UInt8) (len target i : Nat) : Option Nat :=
  if i + 16 ≤ len then
    match ctz16 (mask16 (fun k => buf (i + k) == UInt8.ofNat target)) with
    | some k => some (i + k)
    | none   => none
  else none

theorem simdFind16_unclamped_stop_unsound :
    let buf : Nat → UInt8 := fun idx => if idx == 10 then 42 else 0
    let len := 16
    let stop := 10
    let i := 0
    stop < i + 16 ∧ i + 16 ≤ len ∧
    unclampedSimdFind16 buf len 42 i = some stop ∧
    ¬ (stop < stop) ∧
    scalarByteFindOpt buf len stop 42 i = none := by
  decide

/-- Negative Counterexample 2: omitting the `target < 256` guard lets `target = 256`
    wrap to `UInt8.ofNat 256 = 0` and falsely match byte `0`, while the scalar
    reference compares full `u64`/`Nat` values and returns `stop`. -/
def unguardedSimdFindEither (buf : Nat → UInt8) (len stop b0 b1 i : Nat) : Nat :=
  if i + 16 ≤ min stop len then
    let m0 := mask16 (fun k => buf (i + k) == UInt8.ofNat b0)
    let m1 := mask16 (fun k => buf (i + k) == UInt8.ofNat b1)
    match ctz16 (m0 ||| m1) with
    | some k => i + k
    | none   => stop
  else stop

theorem simdFindEither_wide_target_unsound :
    let buf : Nat → UInt8 := fun _ => 0
    unguardedSimdFindEither buf 16 16 256 99 0 = 0 ∧
    scalarByteFindEither buf 16 16 256 99 0 = 16 ∧
    unguardedSimdFindEither buf 16 16 256 99 0 ≠
      scalarByteFindEither buf 16 16 256 99 0 := by
  decide

/-- Negative Counterexample 3: firing a 16-byte (2×u64) store when `endOff - off = 8`
    (without the `off + 16 ≤ endOff` guard) overwrites byte `8 = endOff`, whereas
    `scalarFill64` leaves byte `8` untouched. -/
def unguardedFill2x64 (mem : Nat → UInt8) (off : Nat) (val : UInt64) : Nat → UInt8 :=
  storeU64 (storeU64 mem off val) (off + 8) val

theorem simdFill2x64_no_tail_guard_unsound :
    let mem : Nat → UInt8 := fun _ => 0
    let off := 0
    let endOff := 8
    let val : UInt64 := 0x0102030405060708
    endOff - off = 8 ∧
    unguardedFill2x64 mem off val endOff ≠ mem endOff ∧
    scalarFill64 mem off endOff val endOff = mem endOff := by
  decide

/-- Negative Counterexample 4: writing `XMM6` without save/restore violates Win64
    nonvolatile register preservation. -/
theorem win64_xmm6_clobber_unsound :
    let xmm6 : Fin 16 := ⟨6, by omega⟩
    let regs : Fin 16 → BitVec 128 := fun _ => 0#128
    isCalleeSavedSimd .win64 xmm6 = true ∧
    isVolatileScratchSimd xmm6 = false ∧
    applySimdWrites regs [(xmm6, 0xDEAD#128)] xmm6 ≠ regs xmm6 := by
  decide

/-- Negative Counterexample 5: a limit without the distance (`min stop len`) finds a pair whose second byte lies
    behind the buffer, and reads there. -/
theorem simdFind2_limit_without_distance_unsound :
    let buf : Nat → UInt8 := fun k => if k == 15 then 104 else if k == 16 then 111 else 0
    simdFind2 buf 99 1 104 111 0 (min 99 16 - 0) 1 = 15 ∧
    scalarByteFind2 buf 16 99 1 104 111 0 = 99 ∧ ¬ (15 + 1 < 16) := by
  decide

-- neon.fire neEA: the vector loop runs while `j + 8 <= q` and
-- `base + x <= base + (lim - 48)`, both modulo 2^64. While `j <= q` and `x <= lim + 16`
-- both sums are exact, so a passed test means every one of the eight elements passes the
-- scalar guards `j < q` and `x <= lim + 8`.
theorem axpy_vector_pass_sound (base x lim j q : Nat)
    (hj : j ≤ q) (hq : q < 4096) (hx : x ≤ lim + 16) (hlim : 48 ≤ lim)
    (hobj : base + lim + 16 < 2 ^ 64)
    (hcount : (j + 8) % 2 ^ 64 ≤ q)
    (hptr : (base + x) % 2 ^ 64 ≤ (base + (lim - 48)) % 2 ^ 64) :
    ∀ k < 8, j + k < q ∧ x + 8 * k ≤ lim + 8 := by
  intro k hk
  omega

-- That range is an invariant: the entry check `j < q`, `x <= lim` establishes it, and a
-- passed test keeps it for the bumped `j + 8` and `x + 64`.
theorem axpy_range_invariant (base x lim j q : Nat)
    (hj : j ≤ q) (hq : q < 4096) (hx : x ≤ lim + 16) (hlim : 48 ≤ lim)
    (hobj : base + lim + 16 < 2 ^ 64)
    (hcount : (j + 8) % 2 ^ 64 ≤ q)
    (hptr : (base + x) % 2 ^ 64 ≤ (base + (lim - 48)) % 2 ^ 64) :
    j + 8 ≤ q ∧ x + 64 ≤ lim + 16 := by
  omega

-- Negative Counterexample (axpy_start): `x = 2^64 - 8` fails `x <= 64`, yet the pointer
-- test passes and the loop would write below the slice; `j = 2^64 - 7` likewise.
theorem axpy_wrapped_start_unsound :
    ∃ base x j : Nat, ¬ x ≤ 64 ∧ (base + x) % 2 ^ 64 ≤ (base + 8) % 2 ^ 64 ∧
      (base + x) % 2 ^ 64 < base ∧ ¬ j < 16 ∧ (j + 8) % 2 ^ 64 ≤ 16 :=
  ⟨4096, 2 ^ 64 - 8, 2 ^ 64 - 7, by decide, by decide, by decide, by decide, by decide⟩

/-! ## Byte scans in 64-byte steps (`xbEF`, `nbFindCore`)

`v j` is the vector test of the byte at index `j` (for `byteFind2` of the pair at
`j` and `j + delta`). `Load` fails when a vector would leave `[0, limit)`, so a
result `some r` says that no step read outside the slice. -/

/-- The `n` lane tests at `i`, if `[i, i + n)` lies below `limit`. -/
def loadLanes (v : Nat → Bool) (limit i n : Nat) : Option (Nat → Bool) :=
  if i + n ≤ limit then some (fun k => v (i + k)) else none

/-- OR of four 16-byte compares, tested once: is there a hit among 64 bytes? -/
def orMask64 (p : Nat → Bool) : Nat :=
  mask16 p ||| mask16 (fun k => p (16 + k)) |||
    mask16 (fun k => p (32 + k)) ||| mask16 (fun k => p (48 + k))

/-- Four 16-bit masks as one 64-bit word: shifts by 16, 32 and 48, then OR. -/
def join64 (p : Nat → Bool) : Nat :=
  mask16 p ||| mask16 (fun k => p (16 + k)) <<< 16 |||
    mask16 (fun k => p (32 + k)) <<< 32 ||| mask16 (fun k => p (48 + k)) <<< 48

/-- Soundness 6: bit `j` of the joined word is lane test `j`, and no bit is set
    at 64 or above, so the 64-bit register holds all of it. -/
theorem join64_testBit (p : Nat → Bool) (j : Nat) :
    (join64 p).testBit j = (decide (j < 64) && p j) := by
  unfold join64
  simp only [Nat.testBit_or, Nat.testBit_shiftLeft, mask16_testBit]
  by_cases a : j < 16
  · have h1 : ¬ 16 ≤ j := by omega
    have h2 : ¬ 32 ≤ j := by omega
    have h3 : ¬ 48 ≤ j := by omega
    have h4 : j < 64 := by omega
    simp [a, h1, h2, h3, h4]
  · by_cases b : j < 32
    · have h1 : 16 ≤ j := by omega
      have h2 : ¬ 32 ≤ j := by omega
      have h3 : ¬ 48 ≤ j := by omega
      have h4 : j < 64 := by omega
      have h5 : j - 16 < 16 := by omega
      have h6 : 16 + (j - 16) = j := by omega
      simp [a, h1, h2, h3, h4, h5, h6]
    · by_cases c : j < 48
      · have h1 : 16 ≤ j := by omega
        have h2 : 32 ≤ j := by omega
        have h3 : ¬ 48 ≤ j := by omega
        have h4 : j < 64 := by omega
        have h5 : ¬ j - 16 < 16 := by omega
        have h6 : j - 32 < 16 := by omega
        have h7 : 32 + (j - 32) = j := by omega
        simp [a, h1, h2, h3, h4, h5, h6, h7]
      · have h1 : 16 ≤ j := by omega
        have h2 : 32 ≤ j := by omega
        have h3 : 48 ≤ j := by omega
        have h5 : ¬ j - 16 < 16 := by omega
        have h6 : ¬ j - 32 < 16 := by omega
        have h7 : 48 + (j - 48) = j := by omega
        by_cases d : j < 64
        · have h8 : j - 48 < 16 := by omega
          simp [a, h1, h2, h3, h5, h6, h7, h8, d]
        · have h8 : ¬ j - 48 < 16 := by omega
          simp [a, h1, h2, h3, h5, h6, h8, d]

/-- `bsf` of the joined word is the first lane that hits. -/
theorem ctzFrom_join64 (p : Nat → Bool) (start fuel : Nat) (h : start + fuel ≤ 64) :
    ctzFrom (join64 p) start fuel = firstHitFrom p start fuel := by
  induction fuel generalizing start with
  | zero => rfl
  | succ k ih =>
    have hs : start < 64 := by omega
    simp only [ctzFrom, firstHitFrom, join64_testBit, hs, decide_true, Bool.true_and]
    split
    · rfl
    · exact ih (start + 1) (by omega)

/-- The emitted schedule. `wide = false`: one 16-byte step if `need16` bytes are
    left, else the byte tail. `wide = true`: 64 bytes at a time while `need64`
    are left; the lowest bit of the joined word is the hit. `next` picks what
    follows a 16-byte step without a hit: x64 takes two of them before it goes
    wide, ARM64 starts wide and then stays narrow. -/
def scanSteps (need16 need64 : Nat) (next : Nat → Bool) (v : Nat → Bool) (limit stop : Nat) :
    Nat → Bool → Nat → Nat → Option Nat
  | 0, _, i, rem => some (scalarFindFuel v stop i rem)
  | f + 1, true, i, rem =>
    if rem < need64 then scanSteps need16 need64 next v limit stop f false i rem
    else match loadLanes v limit i 64 with
      | none => none
      | some p =>
        if orMask64 p = 0 then scanSteps need16 need64 next v limit stop f true (i + 64) (rem - 64)
        else (ctzFrom (join64 p) 0 64).map (i + ·)
  | f + 1, false, i, rem =>
    if rem < need16 then some (scalarFindFuel v stop i rem)
    else match loadLanes v limit i 16 with
      | none => none
      | some p =>
        match ctz16 (mask16 p) with
        | some k => some (i + k)
        | none => scanSteps need16 need64 next v limit stop f (next f) (i + 16) (rem - 16)

theorem orMask64_eq_zero_iff (p : Nat → Bool) :
    orMask64 p = 0 ↔ ∀ k, k < 64 → p k = false := by
  unfold orMask64
  simp only [Nat.or_eq_zero_iff, mask16_eq_zero_iff]
  constructor
  · rintro ⟨⟨⟨h0, h1⟩, h2⟩, h3⟩ k hk
    by_cases a : k < 16
    · exact h0 k a
    · by_cases b : k < 32
      · have := h1 (k - 16) (by omega)
        rwa [show 16 + (k - 16) = k by omega] at this
      · by_cases c : k < 48
        · have := h2 (k - 32) (by omega)
          rwa [show 32 + (k - 32) = k by omega] at this
        · have := h3 (k - 48) (by omega)
          rwa [show 48 + (k - 48) = k by omega] at this
  · intro h
    exact ⟨⟨⟨fun k hk => h k (by omega), fun k hk => h (16 + k) (by omega)⟩,
      fun k hk => h (32 + k) (by omega)⟩, fun k hk => h (48 + k) (by omega)⟩

private theorem scalarFindFuel_skip (v : Nat → Bool) (stop i n rem : Nat)
    (h : ∀ k, k < n → v (i + k) = false) :
    scalarFindFuel v stop i (n + rem) = scalarFindFuel v stop (i + n) rem := by
  have hs := scalarFindFuel_split_chunk v stop i rem n
  have hn : firstHitFrom (fun off => v (i + off)) 0 n = none := by
    rw [firstHitFrom_eq_none_iff]
    intro k _ hk
    exact h k (by omega)
  rw [hn] at hs
  exact hs.symm

/-- Soundness 7: with the guards `16 ≤ rem` and `64 ≤ rem` every schedule loads
    only inside `[i, i + rem)` and returns what the byte loop returns. -/
theorem scanSteps_sound (next v : Nat → Bool) (limit stop : Nat) :
    ∀ fuel wide i rem, i + rem ≤ limit →
      scanSteps 16 64 next v limit stop fuel wide i rem = some (scalarFindFuel v stop i rem) := by
  intro fuel
  induction fuel with
  | zero => intro wide i rem _; cases wide <;> rfl
  | succ f ih =>
    intro wide i rem hlim
    cases wide with
    | true =>
      simp only [scanSteps]
      by_cases hr : rem < 64
      · simp only [hr, ↓reduceIte]
        exact ih false i rem hlim
      · have hin : i + 64 ≤ limit := by omega
        simp only [hr, ↓reduceIte, loadLanes, hin]
        have hsum : 64 + (rem - 64) = rem := by omega
        by_cases hz : orMask64 (fun k => v (i + k)) = 0
        · simp only [hz, ↓reduceIte]
          rw [ih true (i + 64) (rem - 64) (by omega)]
          have := scalarFindFuel_skip v stop i 64 (rem - 64)
            ((orMask64_eq_zero_iff _).mp hz)
          rw [hsum] at this
          rw [this]
        · simp only [hz, ↓reduceIte]
          have hs := scalarFindFuel_split_chunk v stop i (rem - 64) 64
          rw [hsum] at hs
          rw [ctzFrom_join64 _ 0 64 (by omega)]
          cases hh : firstHitFrom (fun k => v (i + k)) 0 64 with
          | some k => simp only [hh] at hs; rw [← hs]; rfl
          | none =>
            exfalso
            apply hz
            rw [orMask64_eq_zero_iff]
            intro k hk
            exact (firstHitFrom_eq_none_iff _ 0 64).mp hh k (by omega) (by omega)
    | false =>
      simp only [scanSteps]
      by_cases hr : rem < 16
      · simp only [hr, ↓reduceIte]
      · have hin : i + 16 ≤ limit := by omega
        simp only [hr, ↓reduceIte, loadLanes, hin]
        have hsum : 16 + (rem - 16) = rem := by omega
        have hs := scalarFindFuel_split_chunk v stop i (rem - 16) 16
        rw [hsum] at hs
        rw [ctz16_mask16, firstHit16]
        cases hh : firstHitFrom (fun k => v (i + k)) 0 16 with
        | some k => simp only [hh] at hs ⊢; rw [hs]
        | none =>
          simp only [hh] at hs ⊢
          rw [ih (next f) (i + 16) (rem - 16) (by omega), hs]

/-- ARM64 does not join the four masks of a 64-byte hit. It tests them in order,
    and the first one that is not empty holds the first hit of all 64 lanes. -/
theorem firstHit_in_quarters (p : Nat → Bool) :
    firstHitFrom p 0 64 = (firstHitFrom p 0 16).or ((firstHitFrom p 16 16).or
      ((firstHitFrom p 32 16).or (firstHitFrom p 48 16))) := by
  have split : ∀ a b s, firstHitFrom p s (a + b) =
      (firstHitFrom p s a).or (firstHitFrom p (s + a) b) := by
    intro a
    induction a with
    | zero => intro b s; simp [firstHitFrom]
    | succ a ih =>
      intro b s
      rw [show a + 1 + b = (a + b) + 1 by omega]
      simp only [firstHitFrom]
      split
      · rfl
      · rw [ih b (s + 1), show s + 1 + a = s + (a + 1) by omega]
  rw [show (64 : Nat) = 16 + (16 + (16 + 16)) by rfl, split, split, split]

/-- The tail step: 16 lanes that end at `i + rem`, with the lanes before `i`
    shifted out (`shl eax, rem; shr eax, 16`, or `lsr` by `4 * (16 - rem)`). -/
def tailLanes (v : Nat → Bool) (i rem : Nat) : Nat → Bool :=
  fun k => decide (k < rem) && v (i + rem - 16 + (16 - rem + k))

/-- Soundness 8: when `16 ≤ i + rem` and `rem < 16` the tail step stays inside
    `[0, i + rem)` and finds what the byte loop finds. -/
theorem tailStep_sound (v : Nat → Bool) (stop i rem : Nat)
    (hrem : rem < 16) (hroom : 16 ≤ i + rem) :
    (∀ k, k < 16 → i + rem - 16 + k < i + rem) ∧
    (match ctz16 (mask16 (tailLanes v i rem)) with
     | some k => i + k
     | none => stop) = scalarFindFuel v stop i rem := by
  refine ⟨fun k hk => by omega, ?_⟩
  have hlane : ∀ k, k < rem → tailLanes v i rem k = v (i + k) := by
    intro k hk
    unfold tailLanes
    rw [show i + rem - 16 + (16 - rem + k) = i + k by omega]
    simp [hk]
  have hout : ∀ k, rem ≤ k → tailLanes v i rem k = false := by
    intro k hk
    unfold tailLanes
    simp [Nat.not_lt.mpr hk]
  have hcong : ∀ (p q : Nat → Bool) n s, (∀ k, s ≤ k → k < s + n → p k = q k) →
      firstHitFrom p s n = firstHitFrom q s n := by
    intro p q n
    induction n with
    | zero => intro s _; rfl
    | succ n ihn =>
      intro s h
      simp only [firstHitFrom, h s (by omega) (by omega)]
      rw [ihn (s + 1) (fun k a b => h k (by omega) (by omega))]
  have hext : ∀ n s, s ≤ rem → rem ≤ s + n →
      firstHitFrom (tailLanes v i rem) s n = firstHitFrom (tailLanes v i rem) s (rem - s) := by
    intro n
    induction n with
    | zero => intro s h1 h2; rw [show rem - s = 0 by omega]
    | succ n ihn =>
      intro s h1 h2
      by_cases he : s = rem
      · subst he
        rw [Nat.sub_self]
        rw [show firstHitFrom (tailLanes v i s) s 0 = none from rfl, firstHitFrom_eq_none_iff]
        intro k hk _
        exact hout k hk
      · rw [show rem - s = (rem - (s + 1)) + 1 by omega]
        simp only [firstHitFrom]
        rw [ihn (s + 1) (by omega) (by omega)]
  rw [ctz16_mask16, firstHit16, hext 16 0 (by omega) (by omega), Nat.sub_zero,
    hcong _ (fun k => v (i + k)) rem 0 (fun k _ hk => hlane k (by omega))]
  have hs := scalarFindFuel_split_chunk v stop i 0 rem
  simpa [scalarFindFuel] using hs

/-- Scalar `byteFind2`: the Fire loop with its three guards, on `Nat`. -/
def loopByteFind2 (buf : Nat → UInt8) (len stop delta b0 b1 : Nat) : Nat → Nat → Nat
  | 0, _ => stop
  | fuel + 1, i =>
    if stop ≤ i ∨ len ≤ i ∨ len - i ≤ delta then stop
    else if (buf i).toNat = b0 ∧ (buf (i + delta)).toNat = b1 then i
    else loopByteFind2 buf len stop delta b0 b1 fuel (i + 1)

/-- The pair test of `byteFind2` on byte lanes. -/
def pairLane (buf : Nat → UInt8) (delta b0 b1 : Nat) (j : Nat) : Bool :=
  (buf j == UInt8.ofNat b0) && (buf (j + delta) == UInt8.ofNat b1)

private theorem loopByteFind2_eq (buf : Nat → UInt8) (len stop delta b0 b1 : Nat)
    (h0 : b0 < 256) (h1 : b1 < 256) :
    ∀ rem i fuel, rem = min stop (len - delta) - i → rem < fuel →
      loopByteFind2 buf len stop delta b0 b1 fuel i =
        scalarFindFuel (pairLane buf delta b0 b1) stop i rem := by
  intro rem
  induction rem with
  | zero =>
    intro i fuel hrem hf
    cases fuel with
    | zero => omega
    | succ f =>
      have : stop ≤ i ∨ len ≤ i ∨ len - i ≤ delta := by omega
      simp only [loopByteFind2, scalarFindFuel, this, ↓reduceIte]
  | succ r ih =>
    intro i fuel hrem hf
    cases fuel with
    | zero => omega
    | succ f =>
      have hg : ¬ (stop ≤ i ∨ len ≤ i ∨ len - i ≤ delta) := by omega
      simp only [loopByteFind2, scalarFindFuel, hg, ↓reduceIte]
      have hp : pairLane buf delta b0 b1 i = true ↔
          (buf i).toNat = b0 ∧ (buf (i + delta)).toNat = b1 := by
        unfold pairLane
        rw [uint8_eq_ofNat_iff _ _ h0, uint8_eq_ofNat_iff _ _ h1]
        simp
      by_cases hh : (buf i).toNat = b0 ∧ (buf (i + delta)).toNat = b1
      · simp [hh, hp.mpr hh]
      · have : ¬ pairLane buf delta b0 b1 i = true := fun h => hh (hp.mp h)
        simp only [hh, this, ↓reduceIte]
        exact ih (i + 1) f (by omega) (by omega)

/-- Soundness 9: `byteFind2` in 64-byte steps over `min stop (len - delta) - i`
    positions returns the first hit of the byte loop, and every position it
    tests has both of its bytes inside the slice. -/
theorem scanFind2_first_hit (next : Nat → Bool) (wide : Bool) (buf : Nat → UInt8)
    (len stop delta b0 b1 i fuel steps : Nat)
    (h0 : b0 < 256) (h1 : b1 < 256)
    (hf : min stop (len - delta) - i < fuel) (hi : i ≤ min stop (len - delta)) :
    scanSteps 16 64 next (pairLane buf delta b0 b1) (min stop (len - delta)) stop steps wide i
        (min stop (len - delta) - i) =
      some (loopByteFind2 buf len stop delta b0 b1 fuel i) ∧
    ∀ j, j < min stop (len - delta) → j < len ∧ j + delta < len := by
  refine ⟨?_, fun j hj => by omega⟩
  rw [scanSteps_sound _ _ _ _ _ _ _ _ (by omega),
    loopByteFind2_eq buf len stop delta b0 b1 h0 h1 _ i fuel rfl hf]

/-- Scalar `byteFind2` whose bytes are OR'ed with a literal first (`xbF3`). -/
def scalarByteFindOr (buf : Nat → UInt8) (m len stop delta b0 b1 : Nat) : Nat → Nat → Nat
  | 0, _ => stop
  | fuel + 1, i =>
    if stop ≤ i ∨ len ≤ i ∨ len - i ≤ delta then stop
    else if (buf i).toNat ||| m = b0 ∧ (buf (i + delta)).toNat ||| m = b1 then i
    else scalarByteFindOr buf m len stop delta b0 b1 fuel (i + 1)

/-- The slice as the vector code sees it: POR (ORR) with copies of the low byte of `m`. -/
def orLanes (buf : Nat → UInt8) (m : Nat) (j : Nat) : UInt8 := buf j ||| UInt8.ofNat m

/-- The byte loop over a slice is the plain loop over the OR'ed one, for a mask below 256. -/
theorem scalarByteFindOr_eq (buf : Nat → UInt8) (m len stop delta b0 b1 : Nat) (hm : m < 256) :
    ∀ fuel i, scalarByteFindOr buf m len stop delta b0 b1 fuel i =
      loopByteFind2 (orLanes buf m) len stop delta b0 b1 fuel i := by
  have hb : ∀ j, (orLanes buf m j).toNat = (buf j).toNat ||| m := by
    intro j
    simp [orLanes, UInt8.toNat_or, Nat.mod_eq_of_lt hm]
  intro fuel
  induction fuel with
  | zero => intro i; rfl
  | succ f ih => intro i; simp only [scalarByteFindOr, loopByteFind2, hb, ih]

/-- Soundness 9b: the masked `byteFind2` in 64-byte steps returns the first hit of its
    byte loop and stays inside the slice, when both bytes have the same mask below 256. -/
theorem scanFindOr_first_hit (next : Nat → Bool) (wide : Bool) (buf : Nat → UInt8)
    (m len stop delta b0 b1 i fuel steps : Nat)
    (hm : m < 256) (h0 : b0 < 256) (h1 : b1 < 256)
    (hf : min stop (len - delta) - i < fuel) (hi : i ≤ min stop (len - delta)) :
    scanSteps 16 64 next (pairLane (orLanes buf m) delta b0 b1) (min stop (len - delta)) stop
        steps wide i (min stop (len - delta) - i) =
      some (scalarByteFindOr buf m len stop delta b0 b1 fuel i) ∧
    ∀ j, j < min stop (len - delta) → j < len ∧ j + delta < len := by
  rw [scalarByteFindOr_eq buf m len stop delta b0 b1 hm]
  exact scanFind2_first_hit next wide (orLanes buf m) len stop delta b0 b1 i fuel steps h0 h1 hf hi

/-- Counterexample 5a: a mask above 255 needs the scalar loop. No byte OR'ed with 256 equals
    1, but the vector register holds only the low byte of the mask, 0, and finds one. -/
theorem scanFindOr_wide_mask_unsound :
    let buf : Nat → UInt8 := fun _ => 1
    scanSteps 16 64 (fun _ => true) (pairLane (orLanes buf 256) 0 1 1) 16 16 1 false 0 16 = some 0 ∧
    scalarByteFindOr buf 256 16 16 0 1 1 17 0 = 16 := by
  decide

/-- Counterexample 5b: one register for two different masks is wrong. With 32 for both
    bytes the pair `@@` passes for the wanted bytes 96 and 96; its second byte OR'ed
    with 8, which the source asks for, is 72. -/
theorem scanFindOr_two_masks_unsound :
    let buf : Nat → UInt8 := fun _ => 64
    pairLane (orLanes buf 32) 1 96 96 0 = true ∧ (buf 1).toNat ||| 8 ≠ 96 := by
  decide

/-- Counterexample 5: with the guard `63 ≤ rem` the 64-byte step reads past a
    slice of 63 bytes; with `64 ≤ rem` it does not. -/
theorem scanSteps_short_guard_unsound :
    let v : Nat → Bool := fun _ => false
    scanSteps 16 63 (fun _ => true) v 63 63 1 true 0 63 = none ∧
    (scanSteps 16 64 (fun _ => true) v 63 63 1 true 0 63).isSome = true := by
  decide

/-- Counterexample 6: `byteFind2` without the clamp to `len - delta` reports a
    pair whose second byte lies past the slice. -/
theorem scanFind2_no_delta_clamp_unsound :
    let buf : Nat → UInt8 := fun j => if j = 15 then 1 else if j = 16 then 2 else 0
    scanSteps 16 64 (fun _ => true) (pairLane buf 1 1 2) 16 16 1 false 0 16 = some 15 ∧
    loopByteFind2 buf 16 16 1 1 2 17 0 = 16 := by
  decide

/-- Counterexample 7: the tail step without the shift finds a byte before `i`. -/
theorem tailStep_no_shift_unsound :
    let v : Nat → Bool := fun j => j == 2
    ctz16 (mask16 (fun k => v (8 + 8 - 16 + k))) = some 2 ∧
    scalarFindFuel v 16 8 8 = 16 := by
  decide

/-! ## Byte masks (`byteEqMask`, `byteLtMask`: `xbMl`/`xbMg`, `nbMask`)

    One lane compares a slice byte with the low 8 bits of the byte operand. The
    guard on operands above 255 is what makes that the comparison of the source. -/

/-- x64 `byteEqMask`: PCMPEQB, PMOVMSKB, joined; then `cmp c,256; sbb; and`. -/
def eqMask (buf : Nat → UInt8) (i c : Nat) : Nat :=
  if c < 256 then join64 (fun k => buf (i + k) == UInt8.ofNat c) else 0

/-- x64 `byteLtMask`: PMINUB, PCMPEQB give "at least c", joined and guarded in the
    same way; the last step inverts all 64 bits. -/
def ltMask (buf : Nat → UInt8) (i c : Nat) : Nat :=
  (2 ^ 64 - 1) ^^^ (if c < 256 then
    join64 (fun k => min (buf (i + k)).toNat (UInt8.ofNat c).toNat == (UInt8.ofNat c).toNat) else 0)

/-- Soundness 10: bit `j` of `byteEqMask` is set exactly when `j < 64` and byte
    `i + j` equals `c`, for every 64-bit `c`. -/
theorem eqMask_testBit (buf : Nat → UInt8) (i c j : Nat) :
    (eqMask buf i c).testBit j = (decide (j < 64) && decide ((buf (i + j)).toNat = c)) := by
  unfold eqMask
  by_cases hc : c < 256
  · simp only [hc, ↓reduceIte, join64_testBit, uint8_eq_ofNat_iff _ _ hc]
    by_cases h : (buf (i + j)).toNat = c <;> simp [h]
  · have h : (buf (i + j)).toNat ≠ c := by have := (buf (i + j)).toNat_lt; omega
    simp [hc, h]

/-- Soundness 11: bit `j` of `byteLtMask` is set exactly when `j < 64` and byte
    `i + j` is below `c`, for every 64-bit `c`. -/
theorem ltMask_testBit (buf : Nat → UInt8) (i c j : Nat) :
    (ltMask buf i c).testBit j = (decide (j < 64) && decide ((buf (i + j)).toNat < c)) := by
  unfold ltMask
  rw [Nat.testBit_xor, Nat.testBit_two_pow_sub_one]
  by_cases hj : j < 64
  · by_cases hc : c < 256
    · have hm : c % 256 = c := Nat.mod_eq_of_lt hc
      simp only [hc, ↓reduceIte, join64_testBit, hj, decide_true, Bool.true_and,
        UInt8.toNat_ofNat', Nat.reducePow, hm]
      by_cases h : (buf (i + j)).toNat < c
      · have : min (buf (i + j)).toNat c ≠ c := by omega
        simp [h, this]
      · have : min (buf (i + j)).toNat c = c := by omega
        simp [h, this]
    · have h : (buf (i + j)).toNat < c := by have := (buf (i + j)).toNat_lt; omega
      simp [hc, hj, h]
  · by_cases hc : c < 256 <;> simp [hc, hj, join64_testBit]

/-- Soundness 12: the proof obligation of a mask keeps all 64 loaded bytes inside
    the slice, and no address wraps for a slice of at most 2^44 bytes. -/
theorem mask_block_in_bounds (v : Nat → Bool) (len i : Nat)
    (hlen : 64 ≤ len) (hi : i ≤ len - 64) (hmax : len ≤ 2 ^ 44) :
    (loadLanes v len i 64).isSome = true ∧ i + 63 < len ∧ i + 63 < 2 ^ 64 := by
  have h : i + 64 ≤ len := by omega
  refine ⟨?_, by omega, by omega⟩
  simp [loadLanes, h]

/-- NEON `sri vd.16b, vn.16b, #k` on one byte: keep the top `k` bits of `d`. -/
def sriByte (d n : BitVec 8) (k : Nat) : BitVec 8 := (d &&& ~~~(0xFF#8 >>> k)) ||| (n >>> k)

/-- A NEON compare result: all ones or all zeros. -/
def laneByte (b : Bool) : BitVec 8 := if b then 0xFF#8 else 0#8

/-- `ld4` puts byte `4*l + r` in lane `l` of register `r`. The SRI steps of `nbMask`
    on one lane of the four compare results leave their bits twice, `r = 0` lowest. -/
def packLane (r0 r1 r2 r3 : Bool) : BitVec 8 :=
  let hi := sriByte (sriByte (laneByte r3) (laneByte r2) 1) (sriByte (laneByte r1) (laneByte r0) 1) 2
  sriByte hi hi 4

/-- `shrn vd.8b, vn.8h, #4` on one halfword. -/
def shrn4 (hi lo : BitVec 8) : BitVec 8 := ((hi ++ lo) >>> 4).setWidth 8

private theorem shrn4_packLane (a b c d e f g h : Bool) :
    shrn4 (packLane e f g h) (packLane a b c d) =
      BitVec.ofBoolListLE [a, b, c, d, e, f, g, h] := by
  cases a <;> cases b <;> cases c <;> cases d <;> cases e <;> cases f <;> cases g <;> cases h <;> rfl

/-- Bit `j` of the D register that `nbMask` moves to the result. -/
def neonMaskBit (p : Nat → Bool) (j : Nat) : Bool :=
  let l := 2 * (j / 8)
  (shrn4 (packLane (p (4 * (l + 1))) (p (4 * (l + 1) + 1)) (p (4 * (l + 1) + 2)) (p (4 * (l + 1) + 3)))
    (packLane (p (4 * l)) (p (4 * l + 1)) (p (4 * l + 2)) (p (4 * l + 3)))).getLsbD (j % 8)

/-- Soundness 13: the NEON packing puts the compare result of byte `j` in bit `j`,
    so ARM64 and x64 return the same word. -/
theorem neonMaskBit_eq (p : Nat → Bool) (j : Nat) : neonMaskBit p j = p j := by
  have hj : j = 8 * (j / 8) + j % 8 := by omega
  have ht : j % 8 < 8 := by omega
  unfold neonMaskBit
  simp only [shrn4_packLane]
  generalize j / 8 = m at hj ⊢
  generalize j % 8 = t at hj ht ⊢
  subst hj
  have cases8 : t = 0 ∨ t = 1 ∨ t = 2 ∨ t = 3 ∨ t = 4 ∨ t = 5 ∨ t = 6 ∨ t = 7 := by omega
  rcases cases8 with h | h | h | h | h | h | h | h <;> subst h <;>
    simp [BitVec.ofBoolListLE] <;> congr 1 <;> omega

/-- Counterexample 8: without the guard above 255, `c = 256 + 88` matches byte 88. -/
theorem eqMask_wide_byte_unsound :
    let buf : Nat → UInt8 := fun _ => 88
    (join64 (fun k => buf (0 + k) == UInt8.ofNat (256 + 88))).testBit 0 = true ∧
    (eqMask buf 0 (256 + 88)).testBit 0 = false := by
  decide

/-- Counterexample 9: without it, nothing is below `c = 256`, although every byte is. -/
theorem ltMask_wide_byte_unsound :
    let buf : Nat → UInt8 := fun _ => 88
    ((2 ^ 64 - 1) ^^^ join64 (fun k => min (buf (0 + k)).toNat (UInt8.ofNat 256).toNat ==
      (UInt8.ofNat 256).toNat)).testBit 0 = false ∧
    (ltMask buf 0 256).testBit 0 = true := by
  decide

/-- Counterexample 10: `i ≤ len - 64` alone wraps for a slice of 10 bytes. It holds
    for `i = 0`, and the load leaves the slice. -/
theorem mask_no_min_length_unsound :
    (0 : UInt64) ≤ (10 : UInt64) - 64 ∧ loadLanes (fun _ => true) 10 0 64 = none := by
  decide

/-- Counterexample 11: the prover must not use one unknown word for a mask inside a
    total function. The masks of blocks 0 and 64 differ, and so do the masks of one
    block before and after a store. -/
theorem mask_one_word_unsound :
    let buf : Nat → UInt8 := fun k => if k = 64 then 1 else 0
    (eqMask buf 0 1 ≠ eqMask buf 64 1) ∧
    (eqMask buf 64 1 ≠ eqMask (fun k => if k = 64 then 0 else buf k) 64 1) := by
  decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``mask16_testBit,
    ``mask16_eq_zero_iff,
    ``mask16_or,
    ``mask16_and,
    ``mask16_all_ones_iff,
    ``ctzFrom_mask16,
    ``ctz16_mask16,
    ``ctz16_mask16_eq_none_iff,
    ``simdFind16_sound,
    ``simdFindEither16_sound,
    ``scalarFind_skip,
    ``find2Lane_of_match,
    ``simdFind2_sound,
    ``simdFind2_reads_inside,
    ``simdEqual16_sound,
    ``simdFill2x64_sound,
    ``crossOs_volatile_simd_sound,
    ``simdFind16_unclamped_stop_unsound,
    ``simdFindEither_wide_target_unsound,
    ``simdFill2x64_no_tail_guard_unsound,
    ``win64_xmm6_clobber_unsound,
    ``simdFind2_limit_without_distance_unsound,

    ``axpy_vector_pass_sound,
    ``axpy_range_invariant,
    ``axpy_wrapped_start_unsound,

    ``join64_testBit,
    ``ctzFrom_join64,
    ``orMask64_eq_zero_iff,
    ``scanSteps_sound,
    ``firstHit_in_quarters,
    ``tailStep_sound,
    ``scanFind2_first_hit,
    ``scalarByteFindOr_eq,
    ``scanFindOr_first_hit,
    ``scanFindOr_wide_mask_unsound,
    ``scanFindOr_two_masks_unsound,
    ``scanSteps_short_guard_unsound,
    ``scanFind2_no_delta_clamp_unsound,
    ``tailStep_no_shift_unsound,
    ``eqMask_testBit,
    ``ltMask_testBit,
    ``mask_block_in_bounds,
    ``neonMaskBit_eq,
    ``eqMask_wide_byte_unsound,
    ``ltMask_wide_byte_unsound,
    ``mask_no_min_length_unsound,
    ``mask_one_word_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.SimdBytes: audited {thms.length} theorems"

run_cmd auditAll

end Fire.SimdBytes
