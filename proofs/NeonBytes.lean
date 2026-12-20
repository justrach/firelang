import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness proofs and concrete negative counterexamples for
-- general ARM64 NEON byte-slice primitives adopted from noahdunnagan/fsearch
-- and added to bootstrap/neon_bytes.fire.
-- Covers:
--   1. ASCII case-fold OR mask (fsearch src/content.rs:3969)
--   2. 64-byte addp.16b / vpaddq_u8 bitmask packing (fsearch src/query.rs:1257)
--   3. 16-lane shrn #4 nibble extraction (fsearch src/content.rs:3975, nbShrnFound)
--   4. 255-iteration u8 -> u16 uadalp + addv batch count (nbByteCount)
--   5. Unsigned byte range + 2-byte class predicate (nbByteFindClass)
--   6. 4-byte negated equality predicate (nbByteFindNot4)
--   7. Lemire 1-tbl low-nibble set lookup (arXiv:2503.01662, nbByteMaskTbl64)
--   8. simdjson pmull inclusive prefix-XOR (arXiv:1902.08318v7, nbPrefixXor64)
--   9. simdjson 2-table nibble classifier (nbByteMaskNibble64)
--  10. Teddy-8 2-byte multi-pattern filter (ICPP 2021, nbByteFindTeddy8)
--  11. Hyperflex-16 associative tbl DFA composition (arXiv:2512.07123, nbDfaScan16)
set_option autoImplicit false
set_option warningAsError true

namespace Fire.NeonBytes

-- ============================================================================
-- Model 1: ASCII case-fold OR mask (fsearch src/content.rs:3969)
-- ============================================================================
def asciiLower (b : UInt8) : UInt8 :=
  if 65 ≤ b.toNat ∧ b.toNat ≤ 90 then UInt8.ofNat (b.toNat + 32) else b

private theorem testBit_eq_div_mod_bool (n t : Nat) :
    n.testBit t = decide (n / 2 ^ t % 2 = 1) := by
  rw [Nat.testBit, Nat.shiftRight_eq_div_pow, Nat.and_comm, Nat.and_one_is_mod]
  by_cases h : n / 2 ^ t % 2 = 1
  · simp [h]
  · have h0 : n / 2 ^ t % 2 = 0 := by omega
    simp [h0]

private theorem lor32_eq (n : Nat) :
    (n ||| 32) = if (n / 32) % 2 = 1 then n else n + 32 := by
  have hbit32 : ∀ t : Nat, (32 : Nat).testBit t = decide (t = 5) := by
    intro t
    by_cases ht : t = 5
    · subst ht; decide
    · have : (32 : Nat) = 1 <<< 5 := rfl
      rw [this, Nat.testBit_shiftLeft]
      simp only [ht, decide_false]
      by_cases h5 : 5 ≤ t
      · simp only [h5, decide_true, Bool.true_and]
        exact Nat.testBit_lt_two_pow (show 1 < 2 ^ (t - 5) from Nat.lt_of_lt_of_le (by omega) (Nat.pow_le_pow_right (by omega) (by omega : 1 ≤ t - 5)))
      · simp [h5]
  have hbit : ∀ t : Nat, (n ||| 32).testBit t = (if (n / 32) % 2 = 1 then n else n + 32).testBit t := by
    intro t
    rw [Nat.testBit_or, hbit32 t]
    by_cases h5 : (n / 32) % 2 = 1
    · rw [ite_eq_left h5]
      by_cases ht : t = 5
      · subst ht; simp [testBit_eq_div_mod_bool, h5]
      · simp [ht]
    · rw [ite_eq_right h5]
      have h0 : (n / 32) % 2 = 0 := by omega
      by_cases ht5 : t < 5
      · simp only [show t ≠ 5 by omega, decide_false, Bool.or_false, testBit_eq_div_mod_bool]
        congr 1
        match t, ht5 with
        | 0, _ => change (n / 1 % 2 = 1) = ((n + 32) / 1 % 2 = 1); congr 1; omega
        | 1, _ => change (n / 2 % 2 = 1) = ((n + 32) / 2 % 2 = 1); congr 1; omega
        | 2, _ => change (n / 4 % 2 = 1) = ((n + 32) / 4 % 2 = 1); congr 1; omega
        | 3, _ => change (n / 8 % 2 = 1) = ((n + 32) / 8 % 2 = 1); congr 1; omega
        | 4, _ => change (n / 16 % 2 = 1) = ((n + 32) / 16 % 2 = 1); congr 1; omega
      · by_cases he5 : t = 5
        · subst he5
          simp [testBit_eq_div_mod_bool]
          omega
        · simp only [he5, decide_false, Bool.or_false, testBit_eq_div_mod_bool]
          have hdiv : (n + 32) / 2 ^ t = n / 2 ^ t := by
            have h64 : 2 ^ t = 64 * 2 ^ (t - 6) := by
              rw [show (64 : Nat) = 2 ^ 6 by rfl, ← Nat.pow_add]; congr 1; omega
            rw [h64, ← Nat.div_div_eq_div_mul, ← Nat.div_div_eq_div_mul]
            congr 1; omega
          rw [hdiv]
  exact Nat.eq_of_testBit_eq hbit

-- Theorem 1: When the target byte `c` is a lowercase ASCII letter ('a'..'z'),
-- `(b ||| 0x20) == c` is equivalent to `asciiLower b == c` for every byte `b`.
theorem asciiFoldMask_sound (b c : UInt8) (hc : 97 ≤ c.toNat ∧ c.toNat ≤ 122) :
    ((b ||| 0x20) == c) = (asciiLower b == c) := by
  have hb : b.toNat < 256 := b.toNat_lt
  have hl : (b ||| 0x20).toNat = if (b.toNat / 32) % 2 = 1 then b.toNat else b.toNat + 32 := by
    change b.toNat ||| 32 = _
    exact lor32_eq b.toNat
  have hr : (asciiLower b).toNat = if 65 ≤ b.toNat ∧ b.toNat ≤ 90 then b.toNat + 32 else b.toNat := by
    simp only [asciiLower]
    split
    · change (b.toNat + 32) % 256 = b.toNat + 32; omega
    · rfl
  apply Bool.eq_iff_iff.mpr
  simp only [beq_iff_eq]
  constructor <;> intro heq
  · have h := congrArg UInt8.toNat heq
    rw [hl] at h
    apply UInt8.eq_of_toBitVec_eq; apply BitVec.eq_of_toNat_eq
    change (asciiLower b).toNat = c.toNat
    rw [hr]
    split at h <;> split <;> omega
  · have h := congrArg UInt8.toNat heq
    rw [hr] at h
    apply UInt8.eq_of_toBitVec_eq; apply BitVec.eq_of_toNat_eq
    change (b ||| 0x20).toNat = c.toNat
    rw [hl]
    split at h <;> split <;> omega

-- Negative Counterexample 2: For a non-letter target like '{' (0x7b),
-- applying OR 0x20 falsely matches '[' (0x5b).
theorem asciiFoldMask_nonletter_unsound :
    let b : UInt8 := 0x5b
    let c : UInt8 := 0x7b
    ((b ||| 0x20) == c) = true ∧ (asciiLower b == c) = false := by
  decide

-- ============================================================================
-- Model 2: 64-byte addp.16b / vpaddq_u8 bitmask packing (fsearch src/query.rs)
-- ============================================================================
def weightByte (i : Nat) : Nat := 1 <<< (i % 8)

def weightedVec (p : Fin 64 → Bool) (v : Nat) : Fin 16 → Nat :=
  fun i => if h : v * 16 + i.val < 64 then
    if p ⟨v * 16 + i.val, h⟩ then weightByte i.val else 0
  else 0

-- Pairwise adjacent byte sum matching ARM64 `addp.16b vD, vN, vM`.
def addp16 (a b : Fin 16 → Nat) : Fin 16 → Nat :=
  fun i =>
    if h : i.val < 8 then
      a ⟨2 * i.val, by omega⟩ + a ⟨2 * i.val + 1, by omega⟩
    else
      b ⟨2 * (i.val - 8), by omega⟩ + b ⟨2 * (i.val - 8) + 1, by omega⟩

def pack64Mask (p : Fin 64 → Bool) : BitVec 64 :=
  let s01 := addp16 (weightedVec p 0) (weightedVec p 1)
  let s23 := addp16 (weightedVec p 2) (weightedVec p 3)
  let s := addp16 s01 s23
  let f := addp16 s s
  BitVec.ofNat 64 <|
    (f ⟨0, by omega⟩ % 256) +
    (f ⟨1, by omega⟩ % 256) * 256 +
    (f ⟨2, by omega⟩ % 256) * 65536 +
    (f ⟨3, by omega⟩ % 256) * 16777216 +
    (f ⟨4, by omega⟩ % 256) * 4294967296 +
    (f ⟨5, by omega⟩ % 256) * 1099511627776 +
    (f ⟨6, by omega⟩ % 256) * 281474976710656 +
    (f ⟨7, by omega⟩ % 256) * 72057594037927936

private def packByte (b0 b1 b2 b3 b4 b5 b6 b7 : Bool) : Nat :=
  (if b0 then 1 else 0) + (if b1 then 2 else 0) + (if b2 then 4 else 0) +
  (if b3 then 8 else 0) + (if b4 then 16 else 0) + (if b5 then 32 else 0) +
  (if b6 then 64 else 0) + (if b7 then 128 else 0)

private theorem packByte_lt (b0 b1 b2 b3 b4 b5 b6 b7 : Bool) :
    packByte b0 b1 b2 b3 b4 b5 b6 b7 < 256 := by
  simp only [packByte]
  cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;>
  cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide

private theorem packByte_bit (b0 b1 b2 b3 b4 b5 b6 b7 : Bool) (r : Fin 8) :
    (BitVec.ofNat 8 (packByte b0 b1 b2 b3 b4 b5 b6 b7)).getLsbD r.val =
    match r.val with
    | 0 => b0 | 1 => b1 | 2 => b2 | 3 => b3
    | 4 => b4 | 5 => b5 | 6 => b6 | _ => b7 := by
  rcases r with ⟨rv, hrv⟩
  have h8 : ∀ (x : Nat), x < 8 → (BitVec.ofNat 8 (packByte b0 b1 b2 b3 b4 b5 b6 b7)).getLsbD x =
      decide (packByte b0 b1 b2 b3 b4 b5 b6 b7 / 2 ^ x % 2 = 1) := by
    intro x hx
    rw [BitVec.getLsbD_ofNat, testBit_eq_div_mod_bool]
    simp [hx]
  rw [h8 rv hrv]
  match rv, hrv with
  | 0, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 1, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 2, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 3, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 4, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 5, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 6, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide
  | 7, _ => simp only [packByte]; cases b0 <;> cases b1 <;> cases b2 <;> cases b3 <;> cases b4 <;> cases b5 <;> cases b6 <;> cases b7 <;> decide

private def pGroup (p : Fin 64 → Bool) (g : Fin 8) : Nat :=
  let base := g.val * 8
  packByte
    (p ⟨base + 0, by omega⟩) (p ⟨base + 1, by omega⟩)
    (p ⟨base + 2, by omega⟩) (p ⟨base + 3, by omega⟩)
    (p ⟨base + 4, by omega⟩) (p ⟨base + 5, by omega⟩)
    (p ⟨base + 6, by omega⟩) (p ⟨base + 7, by omega⟩)

private theorem pGroup_lt (p : Fin 64 → Bool) (g : Fin 8) : pGroup p g < 256 :=
  packByte_lt ..

private theorem addp16_lt (a b : Fin 16 → Nat) (i : Nat) (h : i < 8) :
    addp16 a b ⟨i, by omega⟩ = a ⟨2 * i, by omega⟩ + a ⟨2 * i + 1, by omega⟩ := by
  simp [addp16, h]

private theorem addp16_ge (a b : Fin 16 → Nat) (i : Nat) (h1 : 8 ≤ i) (h2 : i < 16) :
    addp16 a b ⟨i, h2⟩ = b ⟨2 * (i - 8), by omega⟩ + b ⟨2 * (i - 8) + 1, by omega⟩ := by
  simp [addp16, show ¬ i < 8 by omega]

private theorem pack64_f_eq_group (p : Fin 64 → Bool) (g : Fin 8) :
    let s01 := addp16 (weightedVec p 0) (weightedVec p 1)
    let s23 := addp16 (weightedVec p 2) (weightedVec p 3)
    let s := addp16 s01 s23
    let f := addp16 s s
    f ⟨g.val, by omega⟩ = pGroup p g := by
  have hshl : ∀ k : Nat, (1 <<< k : Nat) = 2 ^ k := by
    intro k; simp [Nat.shiftLeft_eq]
  intro s01 s23 s f
  rcases g with ⟨gv, hgv⟩
  match gv, hgv with
  | 0, _ =>
    change addp16 s s ⟨0, by omega⟩ = pGroup p ⟨0, by omega⟩
    rw [addp16_lt s s 0 (by omega)]
    change addp16 s01 s23 ⟨0, by omega⟩ + addp16 s01 s23 ⟨1, by omega⟩ = _
    rw [addp16_lt s01 s23 0 (by omega), addp16_lt s01 s23 1 (by omega)]
    change (addp16 (weightedVec p 0) (weightedVec p 1) ⟨0, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨1, by omega⟩) +
           (addp16 (weightedVec p 0) (weightedVec p 1) ⟨2, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨3, by omega⟩) = _
    simp only [addp16_lt _ _ 0 (by omega), addp16_lt _ _ 1 (by omega),
               addp16_lt _ _ 2 (by omega), addp16_lt _ _ 3 (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (0 < 64) by decide, show (1 < 64) by decide, show (2 < 64) by decide, show (3 < 64) by decide,
               show (4 < 64) by decide, show (5 < 64) by decide, show (6 < 64) by decide, show (7 < 64) by decide,
               dite_true]
    omega
  | 1, _ =>
    change addp16 s s ⟨1, by omega⟩ = pGroup p ⟨1, by omega⟩
    rw [addp16_lt s s 1 (by omega)]
    change addp16 s01 s23 ⟨2, by omega⟩ + addp16 s01 s23 ⟨3, by omega⟩ = _
    rw [addp16_lt s01 s23 2 (by omega), addp16_lt s01 s23 3 (by omega)]
    change (addp16 (weightedVec p 0) (weightedVec p 1) ⟨4, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨5, by omega⟩) +
           (addp16 (weightedVec p 0) (weightedVec p 1) ⟨6, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨7, by omega⟩) = _
    simp only [addp16_lt _ _ 4 (by omega), addp16_lt _ _ 5 (by omega),
               addp16_lt _ _ 6 (by omega), addp16_lt _ _ 7 (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (8 < 64) by decide, show (9 < 64) by decide, show (10 < 64) by decide, show (11 < 64) by decide,
               show (12 < 64) by decide, show (13 < 64) by decide, show (14 < 64) by decide, show (15 < 64) by decide,
               dite_true]
    omega
  | 2, _ =>
    change addp16 s s ⟨2, by omega⟩ = pGroup p ⟨2, by omega⟩
    rw [addp16_lt s s 2 (by omega)]
    change addp16 s01 s23 ⟨4, by omega⟩ + addp16 s01 s23 ⟨5, by omega⟩ = _
    rw [addp16_lt s01 s23 4 (by omega), addp16_lt s01 s23 5 (by omega)]
    change (addp16 (weightedVec p 0) (weightedVec p 1) ⟨8, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨9, by omega⟩) +
           (addp16 (weightedVec p 0) (weightedVec p 1) ⟨10, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨11, by omega⟩) = _
    simp only [addp16_ge _ _ 8 (by omega) (by omega), addp16_ge _ _ 9 (by omega) (by omega),
               addp16_ge _ _ 10 (by omega) (by omega), addp16_ge _ _ 11 (by omega) (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceSub, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (16 < 64) by decide, show (17 < 64) by decide, show (18 < 64) by decide, show (19 < 64) by decide,
               show (20 < 64) by decide, show (21 < 64) by decide, show (22 < 64) by decide, show (23 < 64) by decide,
               dite_true]
    omega
  | 3, _ =>
    change addp16 s s ⟨3, by omega⟩ = pGroup p ⟨3, by omega⟩
    rw [addp16_lt s s 3 (by omega)]
    change addp16 s01 s23 ⟨6, by omega⟩ + addp16 s01 s23 ⟨7, by omega⟩ = _
    rw [addp16_lt s01 s23 6 (by omega), addp16_lt s01 s23 7 (by omega)]
    change (addp16 (weightedVec p 0) (weightedVec p 1) ⟨12, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨13, by omega⟩) +
           (addp16 (weightedVec p 0) (weightedVec p 1) ⟨14, by omega⟩ +
            addp16 (weightedVec p 0) (weightedVec p 1) ⟨15, by omega⟩) = _
    simp only [addp16_ge _ _ 12 (by omega) (by omega), addp16_ge _ _ 13 (by omega) (by omega),
               addp16_ge _ _ 14 (by omega) (by omega), addp16_ge _ _ 15 (by omega) (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceSub, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (24 < 64) by decide, show (25 < 64) by decide, show (26 < 64) by decide, show (27 < 64) by decide,
               show (28 < 64) by decide, show (29 < 64) by decide, show (30 < 64) by decide, show (31 < 64) by decide,
               dite_true]
    omega
  | 4, _ =>
    change addp16 s s ⟨4, by omega⟩ = pGroup p ⟨4, by omega⟩
    rw [addp16_lt s s 4 (by omega)]
    change addp16 s01 s23 ⟨8, by omega⟩ + addp16 s01 s23 ⟨9, by omega⟩ = _
    rw [addp16_ge s01 s23 8 (by omega) (by omega), addp16_ge s01 s23 9 (by omega) (by omega)]
    change (addp16 (weightedVec p 2) (weightedVec p 3) ⟨0, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨1, by omega⟩) +
           (addp16 (weightedVec p 2) (weightedVec p 3) ⟨2, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨3, by omega⟩) = _
    simp only [addp16_lt _ _ 0 (by omega), addp16_lt _ _ 1 (by omega),
               addp16_lt _ _ 2 (by omega), addp16_lt _ _ 3 (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (32 < 64) by decide, show (33 < 64) by decide, show (34 < 64) by decide, show (35 < 64) by decide,
               show (36 < 64) by decide, show (37 < 64) by decide, show (38 < 64) by decide, show (39 < 64) by decide,
               dite_true]
    omega
  | 5, _ =>
    change addp16 s s ⟨5, by omega⟩ = pGroup p ⟨5, by omega⟩
    rw [addp16_lt s s 5 (by omega)]
    change addp16 s01 s23 ⟨10, by omega⟩ + addp16 s01 s23 ⟨11, by omega⟩ = _
    rw [addp16_ge s01 s23 10 (by omega) (by omega), addp16_ge s01 s23 11 (by omega) (by omega)]
    change (addp16 (weightedVec p 2) (weightedVec p 3) ⟨4, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨5, by omega⟩) +
           (addp16 (weightedVec p 2) (weightedVec p 3) ⟨6, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨7, by omega⟩) = _
    simp only [addp16_lt _ _ 4 (by omega), addp16_lt _ _ 5 (by omega),
               addp16_lt _ _ 6 (by omega), addp16_lt _ _ 7 (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (40 < 64) by decide, show (41 < 64) by decide, show (42 < 64) by decide, show (43 < 64) by decide,
               show (44 < 64) by decide, show (45 < 64) by decide, show (46 < 64) by decide, show (47 < 64) by decide,
               dite_true]
    omega
  | 6, _ =>
    change addp16 s s ⟨6, by omega⟩ = pGroup p ⟨6, by omega⟩
    rw [addp16_lt s s 6 (by omega)]
    change addp16 s01 s23 ⟨12, by omega⟩ + addp16 s01 s23 ⟨13, by omega⟩ = _
    rw [addp16_ge s01 s23 12 (by omega) (by omega), addp16_ge s01 s23 13 (by omega) (by omega)]
    change (addp16 (weightedVec p 2) (weightedVec p 3) ⟨8, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨9, by omega⟩) +
           (addp16 (weightedVec p 2) (weightedVec p 3) ⟨10, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨11, by omega⟩) = _
    simp only [addp16_ge _ _ 8 (by omega) (by omega), addp16_ge _ _ 9 (by omega) (by omega),
               addp16_ge _ _ 10 (by omega) (by omega), addp16_ge _ _ 11 (by omega) (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceSub, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (48 < 64) by decide, show (49 < 64) by decide, show (50 < 64) by decide, show (51 < 64) by decide,
               show (52 < 64) by decide, show (53 < 64) by decide, show (54 < 64) by decide, show (55 < 64) by decide,
               dite_true]
    omega
  | 7, _ =>
    change addp16 s s ⟨7, by omega⟩ = pGroup p ⟨7, by omega⟩
    rw [addp16_lt s s 7 (by omega)]
    change addp16 s01 s23 ⟨14, by omega⟩ + addp16 s01 s23 ⟨15, by omega⟩ = _
    rw [addp16_ge s01 s23 14 (by omega) (by omega), addp16_ge s01 s23 15 (by omega) (by omega)]
    change (addp16 (weightedVec p 2) (weightedVec p 3) ⟨12, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨13, by omega⟩) +
           (addp16 (weightedVec p 2) (weightedVec p 3) ⟨14, by omega⟩ +
            addp16 (weightedVec p 2) (weightedVec p 3) ⟨15, by omega⟩) = _
    simp only [addp16_ge _ _ 12 (by omega) (by omega), addp16_ge _ _ 13 (by omega) (by omega),
               addp16_ge _ _ 14 (by omega) (by omega), addp16_ge _ _ 15 (by omega) (by omega),
               weightedVec, weightByte, hshl,
               Nat.reduceMul, Nat.reduceAdd, Nat.reduceSub, Nat.reduceMod, Nat.reducePow,
               pGroup, packByte]
    simp only [show (56 < 64) by decide, show (57 < 64) by decide, show (58 < 64) by decide, show (59 < 64) by decide,
               show (60 < 64) by decide, show (61 < 64) by decide, show (62 < 64) by decide, show (63 < 64) by decide,
               dite_true]
    omega

private theorem pack64_f_eq (p : Fin 64 → Bool) (g : Fin 8) :
    let s01 := addp16 (weightedVec p 0) (weightedVec p 1)
    let s23 := addp16 (weightedVec p 2) (weightedVec p 3)
    let s := addp16 s01 s23
    let f := addp16 s s
    f ⟨g.val, by omega⟩ % 256 = pGroup p g := by
  dsimp only
  rw [pack64_f_eq_group p g]
  exact Nat.mod_eq_of_lt (pGroup_lt p g)

private def selByte (a0 a1 a2 a3 a4 a5 a6 a7 g : Nat) : Nat :=
  match g with
  | 0 => a0 | 1 => a1 | 2 => a2 | 3 => a3
  | 4 => a4 | 5 => a5 | 6 => a6 | _ => a7

private theorem u64_byte_bit (a0 a1 a2 a3 a4 a5 a6 a7 : Nat)
    (h0 : a0 < 256) (h1 : a1 < 256) (h2 : a2 < 256) (h3 : a3 < 256)
    (h4 : a4 < 256) (h5 : a5 < 256) (h6 : a6 < 256) (h7 : a7 < 256)
    (g r : Nat) (hg : g < 8) (hr : r < 8) :
    ((a0 + a1 * 256 + a2 * 65536 + a3 * 16777216 +
      a4 * 4294967296 + a5 * 1099511627776 +
      a6 * 281474976710656 + a7 * 72057594037927936) / (2 ^ (g * 8 + r))) % 2 =
    (selByte a0 a1 a2 a3 a4 a5 a6 a7 g / (2 ^ r)) % 2 := by
  rw [Nat.pow_add, ← Nat.div_div_eq_div_mul]
  have hbyte :
      ((a0 + a1 * 256 + a2 * 65536 + a3 * 16777216 +
        a4 * 4294967296 + a5 * 1099511627776 +
        a6 * 281474976710656 + a7 * 72057594037927936) / (2 ^ (g * 8))) % 256 =
      selByte a0 a1 a2 a3 a4 a5 a6 a7 g := by
    match g, hg with
    | 0, _ => change _ / 1 % 256 = a0; omega
    | 1, _ => change _ / 256 % 256 = a1; omega
    | 2, _ => change _ / 65536 % 256 = a2; omega
    | 3, _ => change _ / 16777216 % 256 = a3; omega
    | 4, _ => change _ / 4294967296 % 256 = a4; omega
    | 5, _ => change _ / 1099511627776 % 256 = a5; omega
    | 6, _ => change _ / 281474976710656 % 256 = a6; omega
    | 7, _ => change _ / 72057594037927936 % 256 = a7; omega
  have hmod : ∀ (x : Nat), x / 2 ^ r % 2 = (x % 256) / 2 ^ r % 2 := by
    intro x
    match r, hr with
    | 0, _ => omega
    | 1, _ => omega
    | 2, _ => omega
    | 3, _ => omega
    | 4, _ => omega
    | 5, _ => omega
    | 6, _ => omega
    | 7, _ => omega
  rw [hmod, hbyte]

-- Theorem 3: Bit `k` of `pack64Mask p` equals predicate `p k` for every lane `k : Fin 64`.
theorem neonPack64_bit_sound (p : Fin 64 → Bool) (k : Fin 64) :
    (pack64Mask p).getLsbD k.val = p k := by
  have heq : pack64Mask p = BitVec.ofNat 64 (
      pGroup p ⟨0, by omega⟩ + pGroup p ⟨1, by omega⟩ * 256 +
      pGroup p ⟨2, by omega⟩ * 65536 + pGroup p ⟨3, by omega⟩ * 16777216 +
      pGroup p ⟨4, by omega⟩ * 4294967296 + pGroup p ⟨5, by omega⟩ * 1099511627776 +
      pGroup p ⟨6, by omega⟩ * 281474976710656 + pGroup p ⟨7, by omega⟩ * 72057594037927936) := by
    simp only [pack64Mask]
    congr 1
    rw [pack64_f_eq p ⟨0, by omega⟩, pack64_f_eq p ⟨1, by omega⟩,
        pack64_f_eq p ⟨2, by omega⟩, pack64_f_eq p ⟨3, by omega⟩,
        pack64_f_eq p ⟨4, by omega⟩, pack64_f_eq p ⟨5, by omega⟩,
        pack64_f_eq p ⟨6, by omega⟩, pack64_f_eq p ⟨7, by omega⟩]
  rw [heq]
  have hk := k.isLt
  let g := k.val / 8
  let r := k.val % 8
  have hg : g < 8 := by omega
  have hr : r < 8 := by omega
  have hgr : g * 8 + r = k.val := by omega
  have hu := u64_byte_bit
    (pGroup p ⟨0, by omega⟩) (pGroup p ⟨1, by omega⟩)
    (pGroup p ⟨2, by omega⟩) (pGroup p ⟨3, by omega⟩)
    (pGroup p ⟨4, by omega⟩) (pGroup p ⟨5, by omega⟩)
    (pGroup p ⟨6, by omega⟩) (pGroup p ⟨7, by omega⟩)
    (pGroup_lt p ⟨0, by omega⟩) (pGroup_lt p ⟨1, by omega⟩)
    (pGroup_lt p ⟨2, by omega⟩) (pGroup_lt p ⟨3, by omega⟩)
    (pGroup_lt p ⟨4, by omega⟩) (pGroup_lt p ⟨5, by omega⟩)
    (pGroup_lt p ⟨6, by omega⟩) (pGroup_lt p ⟨7, by omega⟩)
    g r hg hr
  have hmatch : selByte
      (pGroup p ⟨0, by omega⟩) (pGroup p ⟨1, by omega⟩)
      (pGroup p ⟨2, by omega⟩) (pGroup p ⟨3, by omega⟩)
      (pGroup p ⟨4, by omega⟩) (pGroup p ⟨5, by omega⟩)
      (pGroup p ⟨6, by omega⟩) (pGroup p ⟨7, by omega⟩) g = pGroup p ⟨g, hg⟩ := by
    match g, hg with
    | 0, _ => rfl
    | 1, _ => rfl
    | 2, _ => rfl
    | 3, _ => rfl
    | 4, _ => rfl
    | 5, _ => rfl
    | 6, _ => rfl
    | 7, _ => rfl
  rw [hmatch] at hu
  have hbit : (BitVec.ofNat 64 (
      pGroup p ⟨0, by omega⟩ + pGroup p ⟨1, by omega⟩ * 256 +
      pGroup p ⟨2, by omega⟩ * 65536 + pGroup p ⟨3, by omega⟩ * 16777216 +
      pGroup p ⟨4, by omega⟩ * 4294967296 + pGroup p ⟨5, by omega⟩ * 1099511627776 +
      pGroup p ⟨6, by omega⟩ * 281474976710656 + pGroup p ⟨7, by omega⟩ * 72057594037927936)).getLsbD k.val =
      (BitVec.ofNat 8 (pGroup p ⟨g, hg⟩)).getLsbD r := by
    simp only [BitVec.getLsbD_ofNat, hk, hr, testBit_eq_div_mod_bool]
    rw [← hgr, hu]
  rw [hbit, pGroup, packByte_bit _ _ _ _ _ _ _ _ ⟨r, hr⟩]
  have hrc : r = 0 ∨ r = 1 ∨ r = 2 ∨ r = 3 ∨ r = 4 ∨ r = 5 ∨ r = 6 ∨ r = 7 := by omega
  rcases hrc with h | h | h | h | h | h | h | h <;> (simp only [h]; congr 1; apply Fin.ext; dsimp only; omega)

-- Negative Counterexample 4: Swapping weights 1 and 2 maps lane 0 to bit 1
-- instead of bit 0, corrupting the extracted hit index.
theorem neonPack64_wrong_weight_unsound :
    let badW := fun i : Nat => if i % 8 = 0 then 2 else if i % 8 = 1 then 1 else 1 <<< (i % 8)
    let p : Fin 64 → Bool := fun k => k.val = 0
    let badBits := BitVec.ofNat 64 (badW 0)
    badBits.getLsbD 0 ≠ p ⟨0, by omega⟩ := by
  decide

-- ============================================================================
-- Model 3: 16-lane shrn #4 nibble extraction (fsearch src/content.rs:3975)
-- ============================================================================
def packShrn4 (lanes : Fin 16 → UInt8) : BitVec 64 :=
  BitVec.ofNat 64 <|
    List.foldl (fun acc (i : Fin 16) => acc ||| (((lanes i).toNat >>> 4) &&& 0xF) <<< (i.val * 4))
      0 (List.finRange 16)

private theorem shrn4_fold_nibble (lanes : Fin 16 → UInt8)
    (hmask : ∀ k : Fin 16, lanes k = 0x00 ∨ lanes k = 0xFF)
    (k : Fin 16) :
    (packShrn4 lanes).toNat / (16 ^ k.val) % 16 = if lanes k = 0xFF then 15 else 0 := by
  have hval : ∀ j : Fin 16, ((lanes j).toNat >>> 4) &&& 0xF = if lanes j = 0xFF then 15 else 0 := by
    intro j
    rcases hmask j with hj | hj <;> simp [hj]
  have hlt16 : ∀ j : Fin 16, ((lanes j).toNat >>> 4) &&& 0xF < 16 := by
    intro j; rw [hval j]; split <;> omega
  have htest_fold : ∀ (xs : List (Fin 16)) (acc : Nat) (t : Nat), t < 4 →
      (xs.foldl (fun a (i : Fin 16) => a ||| (((lanes i).toNat >>> 4) &&& 0xF) <<< (i.val * 4)) acc).testBit (k.val * 4 + t) =
      (acc.testBit (k.val * 4 + t) || (decide (k ∈ xs) && (((lanes k).toNat >>> 4) &&& 0xF).testBit t)) := by
    intro xs
    induction xs with
    | nil => intro acc t _; simp
    | cons x rest ih =>
      intro acc t ht
      rw [List.foldl_cons, ih _ t ht, Nat.testBit_or, Nat.testBit_shiftLeft]
      by_cases hkx : k = x
      · subst hkx
        have hge : k.val * 4 ≤ k.val * 4 + t := by omega
        have hsub : k.val * 4 + t - k.val * 4 = t := by omega
        simp only [hge, hsub, decide_true, Bool.true_and, List.mem_cons, true_or]
        cases acc.testBit (k.val * 4 + t) <;>
        cases (((lanes k).toNat >>> 4) &&& 15).testBit t <;>
        cases decide (k ∈ rest) <;> rfl
      · have hne : x.val ≠ k.val := fun he => hkx (Fin.ext he.symm)
        by_cases hlt : k.val < x.val
        · have hnotle : ¬ (x.val * 4 ≤ k.val * 4 + t) := by omega
          simp [hnotle, hkx]
        · have hxk : x.val < k.val := by omega
          have hle : x.val * 4 ≤ k.val * 4 + t := by omega
          have hge4 : 4 ≤ k.val * 4 + t - x.val * 4 := by omega
          have hf : (((lanes x).toNat >>> 4) &&& 0xF).testBit (k.val * 4 + t - x.val * 4) = false :=
            Nat.testBit_lt_two_pow (Nat.lt_of_lt_of_le (hlt16 x) (Nat.pow_le_pow_right (by decide : 1 ≤ 2) hge4))
          simp [hle, hf, hkx]
  have hbit_eq : ∀ t : Nat, t < 4 →
      (packShrn4 lanes).toNat.testBit (k.val * 4 + t) = (if lanes k = 0xFF then 15 else 0).testBit t := by
    intro t ht
    rw [packShrn4, BitVec.toNat_ofNat, Nat.testBit_mod_two_pow]
    have hlt64 : k.val * 4 + t < 64 := by omega
    simp only [hlt64, decide_true, Bool.true_and]
    rw [htest_fold (List.finRange 16) 0 t ht]
    simp [List.mem_finRange, hval]
  have hmod16 : ∀ (x t : Nat), t < 4 → (x % 16).testBit t = x.testBit t := by
    intro x t ht
    rw [show (16 : Nat) = 2 ^ 4 by rfl, Nat.testBit_mod_two_pow]
    simp [ht]
  have hpow16 : ∀ m : Nat, 16 ^ m = 2 ^ (m * 4) := by
    intro m
    rw [show (16 : Nat) = 2 ^ 4 by rfl, ← Nat.pow_mul, Nat.mul_comm]
  exact Nat.eq_of_testBit_eq fun t => by
    by_cases ht : t < 4
    · rw [hmod16 _ t ht, hpow16 k.val, Nat.testBit_div_two_pow, Nat.add_comm]
      exact hbit_eq t ht
    · have ht4 : 4 ≤ t := by omega
      have h1 : (packShrn4 lanes).toNat / 16 ^ k.val % 16 < 2 ^ 4 := Nat.mod_lt _ (by decide)
      have h2 : (if lanes k = 0xFF then 15 else 0) < 2 ^ 4 := by split <;> decide
      rw [Nat.testBit_lt_two_pow (Nat.lt_of_lt_of_le h1 (Nat.pow_le_pow_right (by decide) ht4)),
          Nat.testBit_lt_two_pow (Nat.lt_of_lt_of_le h2 (Nat.pow_le_pow_right (by decide) ht4))]

-- Theorem 5: When every lane is strictly `0x00` or `0xFF`, nibble `k` of `packShrn4`
-- is `0xF` iff `lanes k = 0xFF` and `0x0` iff `lanes k = 0x00`.
theorem shrn4_lane_bit_sound (lanes : Fin 16 → UInt8)
    (hmask : ∀ k : Fin 16, lanes k = 0x00 ∨ lanes k = 0xFF)
    (k : Fin 16) :
    ((packShrn4 lanes).extractLsb' (k.val * 4) 4 = 0xF#4) ↔ lanes k = 0xFF := by
  have hnib := shrn4_fold_nibble lanes hmask k
  have hpow : 2 ^ (k.val * 4) = 16 ^ k.val := by
    rw [Nat.mul_comm, Nat.pow_mul]
  have hext : ((packShrn4 lanes).extractLsb' (k.val * 4) 4).toNat =
      (packShrn4 lanes).toNat / 16 ^ k.val % 16 := by
    simp [BitVec.extractLsb'_toNat, Nat.shiftRight_eq_div_pow, hpow]
  constructor
  · intro heq
    have hv : (packShrn4 lanes).toNat / 16 ^ k.val % 16 = 15 := by
      rw [← hext, heq]; rfl
    rw [hnib] at hv
    split at hv
    · assumption
    · omega
  · intro hk
    apply BitVec.eq_of_toNat_eq
    rw [hext, hnib, ite_eq_left hk]
    rfl

-- Negative Counterexample 6: A non-mask lane value `0x01` shifts to `0x0`
-- under `shrn #4`, silently dropping the match.
theorem shrn4_nonmask_lane_unsound :
    let lanes : Fin 16 → UInt8 := fun k => if k.val = 0 then 0x01 else 0x00
    (packShrn4 lanes).extractLsb' 0 4 = 0#4 ∧ lanes ⟨0, by omega⟩ ≠ 0x00 := by
  decide

-- ============================================================================
-- Model 4: 255-iteration u8 -> u16 uadalp + addv batch count (nbByteCount)
-- ============================================================================
-- Theorem 7: Subtracting `cmeq` output 0xFF wraps mod 256 to `+1`, and any
-- batch of at most 255 iterations over 64-byte chunks (4 vectors x 16 lanes)
-- fits strictly without wrapping u8 lanes (<= 255), uadalp u16 lanes (<= 2040),
-- or addv.8h total (<= 16320).
theorem countBatch_no_overflow_sound (b : UInt8) (iters : Nat) (h : iters ≤ 255) :
    (b - 0xFF = b + 1) ∧
    iters ≤ 255 ∧
    iters * 8 ≤ 65535 ∧
    iters * 64 ≤ 65535 := by
  refine ⟨?_, h, by omega, by omega⟩
  apply UInt8.eq_of_toBitVec_eq
  apply BitVec.eq_of_toNat_eq
  have hb : b.toNat < 256 := b.toNat_lt
  change (256 - 255 + b.toNat) % 256 = (b.toNat + 1) % 256
  omega

-- Negative Counterexample 8: 256 consecutive matches wrap a u8 accumulator lane to 0.
theorem countBatch_256_wraps_unsound :
    (256 : Nat) % 256 = 0 ∧ (256 : Nat) % 256 ≠ 256 := by
  decide

-- ============================================================================
-- Model 5: Unsigned byte range + 2-byte class predicate (nbByteFindClass)
-- ============================================================================
-- Theorem 9: With prologue guards `lo, hi, b0, b1 <= 255`, NEON unsigned byte
-- compares (`cmhi lo, c` || `cmhs c, hi` || `cmeq c, b0` || `cmeq c, b1`)
-- match the scalar u64 predicate for every byte `c`.
theorem byteFindClass_sound (lo hi b0 b1 : Nat)
    (hlo : lo ≤ 255) (hhi : hi ≤ 255) (hb0 : b0 ≤ 255) (hb1 : b1 ≤ 255)
    (c : UInt8) :
    ((UInt8.ofNat lo > c) ∨ (c ≥ UInt8.ofNat hi) ∨ (c = UInt8.ofNat b0) ∨ (c = UInt8.ofNat b1)) ↔
    (c.toNat < lo ∨ c.toNat ≥ hi ∨ c.toNat = b0 ∨ c.toNat = b1) := by
  have h1 : (UInt8.ofNat lo).toNat = lo := Nat.mod_eq_of_lt (by omega)
  have h2 : (UInt8.ofNat hi).toNat = hi := Nat.mod_eq_of_lt (by omega)
  have h3 : (UInt8.ofNat b0).toNat = b0 := Nat.mod_eq_of_lt (by omega)
  have h4 : (UInt8.ofNat b1).toNat = b1 := Nat.mod_eq_of_lt (by omega)
  simp only [UInt8.lt_iff_toNat_lt, UInt8.le_iff_toNat_le, h1, h2]
  constructor
  · intro hp
    rcases hp with h | h | h | h
    · left; exact h
    · right; left; exact h
    · right; right; left; rw [h, h3]
    · right; right; right; rw [h, h4]
  · intro hp
    rcases hp with h | h | h | h
    · left; exact h
    · right; left; exact h
    · right; right; left; exact UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq (by change c.toNat = (UInt8.ofNat b0).toNat; rw [h3]; exact h))
    · right; right; right; exact UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq (by change c.toNat = (UInt8.ofNat b1).toNat; rw [h4]; exact h))

-- Negative Counterexample 10: Passing `hi = 256` without the prologue guard
-- truncates `UInt8.ofNat 256` to `0`, making `c >= 0` spuriously true for 'A' (65).
theorem byteFindClass_hi256_trunc_unsound :
    let c : UInt8 := 65
    let hi : Nat := 256
    (c ≥ UInt8.ofNat hi) ∧ ¬ (c.toNat ≥ hi) := by
  decide

-- ============================================================================
-- Model 6: 4-byte negated equality predicate (nbByteFindNot4)
-- ============================================================================
-- Theorem 11: With prologue guards `b0, b1, b2, b3 <= 255`, NEON negated
-- 4-byte compare (`mvn (cmeq c b0 || cmeq c b1 || cmeq c b2 || cmeq c b3)`)
-- matches the scalar inequality predicate for every byte `c`.
theorem byteFindNot4_sound (b0 b1 b2 b3 : Nat)
    (hb0 : b0 ≤ 255) (hb1 : b1 ≤ 255) (hb2 : b2 ≤ 255) (hb3 : b3 ≤ 255)
    (c : UInt8) :
    ¬ (c = UInt8.ofNat b0 ∨ c = UInt8.ofNat b1 ∨ c = UInt8.ofNat b2 ∨ c = UInt8.ofNat b3) ↔
    (c.toNat ≠ b0 ∧ c.toNat ≠ b1 ∧ c.toNat ≠ b2 ∧ c.toNat ≠ b3) := by
  have h0 : (UInt8.ofNat b0).toNat = b0 := Nat.mod_eq_of_lt (by omega)
  have h1 : (UInt8.ofNat b1).toNat = b1 := Nat.mod_eq_of_lt (by omega)
  have h2 : (UInt8.ofNat b2).toNat = b2 := Nat.mod_eq_of_lt (by omega)
  have h3 : (UInt8.ofNat b3).toNat = b3 := Nat.mod_eq_of_lt (by omega)
  constructor
  · intro hn
    refine ⟨?_, ?_, ?_, ?_⟩
    · intro he; exact hn (Or.inl (UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq (by change c.toNat = (UInt8.ofNat b0).toNat; rw [h0]; exact he))))
    · intro he; exact hn (Or.inr (Or.inl (UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq (by change c.toNat = (UInt8.ofNat b1).toNat; rw [h1]; exact he)))))
    · intro he; exact hn (Or.inr (Or.inr (Or.inl (UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq (by change c.toNat = (UInt8.ofNat b2).toNat; rw [h2]; exact he))))))
    · intro he; exact hn (Or.inr (Or.inr (Or.inr (UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq (by change c.toNat = (UInt8.ofNat b3).toNat; rw [h3]; exact he))))))
  · intro ⟨n0, n1, n2, n3⟩ ho
    rcases ho with he | he | he | he
    · exact n0 (by rw [he, h0])
    · exact n1 (by rw [he, h1])
    · exact n2 (by rw [he, h2])
    · exact n3 (by rw [he, h3])

-- Negative Counterexample 12: Passing `b0 = 256` without the prologue guard
-- truncates `UInt8.ofNat 256` to `0`, falsely excluding byte `0x00`.
theorem byteFindNot4_gt255_unsound :
    let c : UInt8 := 0
    let b0 : Nat := 256
    ¬ (¬ (c = UInt8.ofNat b0)) ∧ c.toNat ≠ b0 := by
  decide

-- ============================================================================
-- Model 7: Lemire 1-tbl low-nibble set lookup (arXiv:2503.01662)
-- ============================================================================
def loNib (c : UInt8) : Fin 16 := ⟨c.toNat % 16, Nat.mod_lt _ (by decide)⟩
def hiNib (c : UInt8) : Fin 16 := ⟨c.toNat / 16, Nat.div_lt_of_lt_mul c.toNat_lt⟩

def wsLut (k : Fin 16) : UInt8 :=
  match k.val with
  | 0 => 32 | 9 => 9 | 10 => 10 | 13 => 13 | 15 => 0 | _ => 0xFF

private theorem wsLut_pq : ∀ (p q : Fin 16),
    (wsLut p == UInt8.ofNat (q.val * 16 + p.val)) =
    (q.val * 16 + p.val == 32 || q.val * 16 + p.val == 9 || q.val * 16 + p.val == 10 || q.val * 16 + p.val == 13) := by
  decide

-- Theorem 13: Single low-nibble table lookup `wsLut[c & 15] == c` matches
-- exactly `{ ' ', '\t', '\n', '\r' }` for every byte `c : UInt8`.
theorem lemireTbl1_sound (c : UInt8) :
    (wsLut (loNib c) == c) =
    (c == 32 || c == 9 || c == 10 || c == 13) := by
  have h := wsLut_pq (loNib c) (hiNib c)
  have hrec : (hiNib c).val * 16 + (loNib c).val = c.toNat := by dsimp [hiNib, loNib]; omega
  rw [hrec, UInt8.ofNat_toNat] at h
  rw [h]
  apply Bool.eq_iff_iff.mpr
  simp only [Bool.or_eq_true, beq_iff_eq]
  have heq : ∀ x : UInt8, (c = x) ↔ (c.toNat = x.toNat) := fun x =>
    ⟨fun h => congrArg UInt8.toNat h, fun h => UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq h)⟩
  rw [heq 32, heq 9, heq 10, heq 13]; rfl

-- Negative Counterexample 14: Filling slot 15 with sentinel 0xFF falsely matches byte 0xFF.
theorem lemireTbl1_collision_unsound :
    let badLut : Fin 16 → UInt8 := fun k => if k.val = 15 then 0xFF else wsLut k
    let c : UInt8 := 0xFF
    (badLut (loNib c) == c) = true ∧ ¬ (c = 32 ∨ c = 9 ∨ c = 10 ∨ c = 13) := by
  decide

-- ============================================================================
-- Model 8: simdjson pmull inclusive prefix-XOR (arXiv:1902.08318v7)
-- ============================================================================
def pXorStep (k : Nat) (x : BitVec 64) : BitVec 64 := x ^^^ (x <<< k)

def prefixXor64 (m : BitVec 64) : BitVec 64 :=
  pXorStep 32 (pXorStep 16 (pXorStep 8 (pXorStep 4 (pXorStep 2 (pXorStep 1 m)))))

def xorRange (m : BitVec 64) (i : Nat) : Nat → Bool
  | 0 => false
  | k + 1 => Bool.xor (xorRange m i k) (if k ≤ i then m.getLsbD (i - k) else false)

-- Exact F_2[x] carry-less product with all-ones: bit i is XOR of bits 0..i of m.
def clmulAllOnesBit (m : BitVec 64) (i : Nat) : Bool := xorRange m i (i + 1)

private theorem xorRange_add (m : BitVec 64) (i a b : Nat) :
    xorRange m i (a + b) = Bool.xor (xorRange m i a) (if a ≤ i then xorRange m (i - a) b else false) := by
  induction b with
  | zero => simp [xorRange]
  | succ b ih =>
    rw [show a + (b + 1) = (a + b) + 1 by omega, xorRange, ih]
    by_cases ha : a ≤ i
    · rw [ite_eq_left ha, ite_eq_left ha, xorRange]
      have hcond : (a + b ≤ i) ↔ (b ≤ i - a) := by omega
      have hidx : i - (a + b) = i - a - b := by omega
      rw [Bool.xor_assoc]
      congr 2
      by_cases hb : b ≤ i - a
      · rw [ite_eq_left (hcond.mpr hb), ite_eq_left hb, hidx]
      · rw [ite_eq_right (mt hcond.mp hb), ite_eq_right hb]
    · rw [ite_eq_right ha, ite_eq_right ha, ite_eq_right (by omega : ¬ a + b ≤ i)]
      simp

private theorem pXorStep_bit (k : Nat) (x : BitVec 64) (i : Nat) (hi : i < 64) :
    (pXorStep k x).getLsbD i = Bool.xor (x.getLsbD i) (if k ≤ i then x.getLsbD (i - k) else false) := by
  simp only [pXorStep, BitVec.getLsbD_xor, BitVec.getLsbD_shiftLeft, hi, decide_true, Bool.true_and]
  by_cases h : k ≤ i
  · simp [h, show ¬ i < k by omega]
  · simp [h, show i < k by omega]

private theorem pXorStep_doubles (m x : BitVec 64) (k : Nat)
    (hx : ∀ i : Nat, i < 64 → x.getLsbD i = xorRange m i k) :
    ∀ i : Nat, i < 64 → (pXorStep k x).getLsbD i = xorRange m i (k + k) := by
  intro i hi
  rw [pXorStep_bit k x i hi, hx i hi, xorRange_add m i k k]
  congr 1
  by_cases hk : k ≤ i
  · rw [ite_eq_left hk, ite_eq_left hk, hx (i - k) (by omega)]
  · rw [ite_eq_right hk, ite_eq_right hk]

private theorem xorRange_pad (m : BitVec 64) (i extra : Nat) :
    xorRange m i ((i + 1) + extra) = xorRange m i (i + 1) := by
  induction extra with
  | zero => rfl
  | succ e ih =>
    rw [show i + 1 + (e + 1) = (i + 1 + e) + 1 by omega, xorRange, ih, ite_eq_right (by omega)]
    simp

-- Theorem 15: The 6-stage doubling shift-XOR (equivalent to F_2[x] `pmull` by `~0`)
-- computes the exact inclusive prefix-XOR over all 64 bit positions.
theorem pmull_prefixXor64_sound (m : BitVec 64) (i : Fin 64) :
    (prefixXor64 m).getLsbD i.val = clmulAllOnesBit m i.val := by
  have h1 : ∀ j, j < 64 → m.getLsbD j = xorRange m j 1 := fun j _ => by simp [xorRange]
  have h2 := pXorStep_doubles m m 1 h1
  have h4 := pXorStep_doubles m _ 2 h2
  have h8 := pXorStep_doubles m _ 4 h4
  have h16 := pXorStep_doubles m _ 8 h8
  have h32 := pXorStep_doubles m _ 16 h16
  have h64 := pXorStep_doubles m _ 32 h32
  rw [prefixXor64, h64 i.val i.isLt, clmulAllOnesBit]
  have : 32 + 32 = (i.val + 1) + (63 - i.val) := by omega
  rw [this, xorRange_pad]

-- Negative Counterexample 16: Failing to mask out an escaped quote `\"` at index 2
-- falsely toggles bit 3 out of the quoted-string state.
theorem prefixXor64_escaped_quote_unsound :
    let rawQuotes : BitVec 64 := (1#64 <<< 0) ||| (1#64 <<< 2) ||| (1#64 <<< 5)
    let realQuotes : BitVec 64 := (1#64 <<< 0) ||| (1#64 <<< 5)
    (prefixXor64 rawQuotes).getLsbD 3 = false ∧ (prefixXor64 realQuotes).getLsbD 3 = true := by
  decide

-- ============================================================================
-- Model 9: simdjson 2-table nibble classifier (nbByteMaskNibble64)
-- ============================================================================
def jsonLo (k : Fin 16) : UInt8 :=
  match k.val with | 10 => 4 | 11 => 1 | 12 => 2 | 13 => 1 | _ => 0

def jsonHi (k : Fin 16) : UInt8 :=
  match k.val with | 2 => 2 | 3 => 4 | 5 => 1 | 7 => 1 | _ => 0

private theorem jsonNibble_pq : ∀ (p q : Fin 16),
    ((jsonLo p &&& jsonHi q) &&& (7 : UInt8) != 0) =
    decide (q.val * 16 + p.val = 123 ∨ q.val * 16 + p.val = 125 ∨ q.val * 16 + p.val = 91 ∨
            q.val * 16 + p.val = 93 ∨ q.val * 16 + p.val = 58 ∨ q.val * 16 + p.val = 44) := by
  decide

-- Theorem 17: With `bits <= 255`, NEON `cmtst` over `(lo[c & 15] & hi[c >> 4])`
-- matches the scalar u64 bit-test, and `jsonLo`/`jsonHi` with `bits = 7` match
-- exactly `{ '{', '}', '[', ']', ':', ',' }` for every byte `c : UInt8`.
theorem nibbleClass_sound (lo hi : Fin 16 → UInt8) (bits : Nat) (hbits : bits ≤ 255) (c : UInt8) :
    (((lo (loNib c) &&& hi (hiNib c)) &&& UInt8.ofNat bits != 0) ↔
     ((((lo (loNib c)).toNat &&& (hi (hiNib c)).toNat) &&& bits) ≠ 0)) ∧
    (((jsonLo (loNib c) &&& jsonHi (hiNib c)) &&& (7 : UInt8) != 0) ↔
     (c = 123 ∨ c = 125 ∨ c = 91 ∨ c = 93 ∨ c = 58 ∨ c = 44)) := by
  have hb : (UInt8.ofNat bits).toNat = bits := Nat.mod_eq_of_lt (by omega)
  constructor
  · have hneq : ∀ x : UInt8, (x != 0) ↔ x.toNat ≠ 0 := fun x => by
      simp only [bne_iff_ne, ne_eq]
      exact ⟨fun h ht => h (UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq ht)), fun h hx => h (congrArg UInt8.toNat hx)⟩
    rw [hneq]
    change (((lo (loNib c)).toNat &&& (hi (hiNib c)).toNat) &&& (UInt8.ofNat bits).toNat) ≠ 0 ↔ _
    rw [hb]
  · have hsp := jsonNibble_pq (loNib c) (hiNib c)
    have hrec : (hiNib c).val * 16 + (loNib c).val = c.toNat := by dsimp [hiNib, loNib]; omega
    rw [hrec] at hsp
    have heq : ∀ x : UInt8, (c = x) ↔ (c.toNat = x.toNat) := fun x =>
      ⟨fun h => congrArg UInt8.toNat h, fun h => UInt8.eq_of_toBitVec_eq (BitVec.eq_of_toNat_eq h)⟩
    rw [heq 123, heq 125, heq 91, heq 93, heq 58, heq 44, hsp]
    exact decide_eq_true_iff

-- Negative Counterexample 18: Passing `bits = 256` without the prologue guard
-- truncates `UInt8.ofNat 256` to `0`, silently missing `'{'` (123).
theorem nibbleClass_bits256_unsound :
    let c : UInt8 := 123
    let bits : Nat := 256
    ((jsonLo (loNib c) &&& jsonHi (hiNib c)) &&& UInt8.ofNat bits = 0) ∧
    (((jsonLo (loNib c)).toNat &&& (jsonHi (hiNib c)).toNat) &&& bits = 0 ∧
     ((jsonLo (loNib c)).toNat &&& (jsonHi (hiNib c)).toNat) = 1) := by
  decide

-- ============================================================================
-- Model 10: Teddy-8 2-byte multi-pattern nibble filter (ICPP 2021)
-- ============================================================================
-- Theorem 19: If bucket `b` sets bit `b` in both nibble tables for `(p0, p1)`,
-- then whenever `(c0, c1) = (p0, p1)` the Teddy-8 intersection is nonzero
-- (zero false negatives).
theorem teddy8_no_false_negatives_sound
    (lo0 hi0 lo1 hi1 : Fin 16 → UInt8) (b : Fin 8) (p0 p1 c0 c1 : UInt8)
    (hl0 : (lo0 (loNib p0)).toNat.testBit b.val = true)
    (hh0 : (hi0 (hiNib p0)).toNat.testBit b.val = true)
    (hl1 : (lo1 (loNib p1)).toNat.testBit b.val = true)
    (hh1 : (hi1 (hiNib p1)).toNat.testBit b.val = true)
    (hm : c0 = p0 ∧ c1 = p1) :
    ((lo0 (loNib c0) &&& hi0 (hiNib c0)) &&& (lo1 (loNib c1) &&& hi1 (hiNib c1))) ≠ 0 := by
  rw [hm.1, hm.2]
  intro hz
  have ht := congrArg (fun x : UInt8 => x.toNat.testBit b.val) hz
  change (((lo0 (loNib p0)).toNat &&& (hi0 (hiNib p0)).toNat) &&&
          ((lo1 (loNib p1)).toNat &&& (hi1 (hiNib p1)).toNat)).testBit b.val =
         (0 : Nat).testBit b.val at ht
  simp only [Nat.testBit_and, hl0, hh0, hl1, hh1, Bool.and_self, Nat.zero_testBit] at ht
  exact Bool.noConfusion ht

-- Negative Counterexample 20: Dropping the high-nibble mask causes `'A'` (0x41)
-- to falsely collide with `'a'` (0x61) under bucket 0.
theorem teddy8_lo_only_collision_unsound :
    let lo0 : Fin 16 → UInt8 := fun k => if k.val = 1 then 1 else 0
    let a : UInt8 := 0x61
    let capA : UInt8 := 0x41
    lo0 (loNib a) = 1 ∧ a ≠ capA := by
  decide

-- ============================================================================
-- Model 11: Hyperflex-16 associative tbl DFA composition (arXiv:2512.07123)
-- ============================================================================
def tbl16 (t : Fin 16 → UInt8) (idx : UInt8) : UInt8 :=
  if h : idx.toNat < 16 then t ⟨idx.toNat, h⟩ else 0

def tbl16M (t : Fin 16 → UInt8) (idx : UInt8) : UInt8 :=
  tbl16 (fun s => t s &&& 0x0F) (idx &&& 0x0F)

private theorem tbl16M_lt16 (t : Fin 16 → UInt8) (x : UInt8) :
    (tbl16M t x).toNat < 16 := by
  have hmask : ∀ y : UInt8, (y &&& 0x0F).toNat < 16 := fun y => by
    change y.toNat &&& 15 < 2 ^ 4
    exact Nat.and_lt_two_pow y.toNat (by decide : 15 < 2 ^ 4)
  simp only [tbl16M, tbl16, hmask x, dite_true]
  exact hmask _

private theorem and15_lt (y : UInt8) (hy : y.toNat < 16) : y &&& 0x0F = y := by
  apply UInt8.eq_of_toBitVec_eq; apply BitVec.eq_of_toNat_eq
  change y.toNat &&& 15 = y.toNat
  have : (15 : Nat) = 2 ^ 4 - 1 := rfl
  rw [this, Nat.and_two_pow_sub_one_eq_mod]
  exact Nat.mod_eq_of_lt hy

private theorem tbl16M_apply (f : Fin 16 → UInt8) (y : UInt8)
    (hf : ∀ i, (f i).toNat < 16) (hy : y.toNat < 16) :
    tbl16M f y = f ⟨y.toNat, hy⟩ := by
  simp only [tbl16M, tbl16, and15_lt y hy, hy, dite_true]
  exact and15_lt (f ⟨y.toNat, hy⟩) (hf ⟨y.toNat, hy⟩)

-- Theorem 21: For masked 16-state tables, associative parallel tree composition
-- `t03 = (t3 ∘ t2) ∘ (t1 ∘ t0)` equals serial evaluation `t3(t2(t1(t0(s))))`
-- for every state `s < 16`, and preserves every absorbing/escape fixed point `e`.
theorem hyperflex16_assoc_sound
    (t0 t1 t2 t3 : Fin 16 → UInt8) (s e : UInt8)
    (hs : s.toNat < 16)
    (he : e.toNat < 16)
    (hf0 : tbl16M t0 e = e) (hf1 : tbl16M t1 e = e)
    (hf2 : tbl16M t2 e = e) (hf3 : tbl16M t3 e = e) :
    let t01 : Fin 16 → UInt8 := fun i => tbl16M t1 (tbl16M t0 (UInt8.ofNat i.val))
    let t23 : Fin 16 → UInt8 := fun i => tbl16M t3 (tbl16M t2 (UInt8.ofNat i.val))
    let t03 : Fin 16 → UInt8 := fun i => tbl16M t23 (tbl16M t01 (UInt8.ofNat i.val))
    tbl16M t03 s = tbl16M t3 (tbl16M t2 (tbl16M t1 (tbl16M t0 s))) ∧
    tbl16M t03 e = e := by
  intro t01 t23 t03
  have hu : ∀ y : UInt8, UInt8.ofNat y.toNat = y := fun _ => UInt8.ofNat_toNat
  have h01_lt : ∀ i : Fin 16, (t01 i).toNat < 16 := fun _ => tbl16M_lt16 _ _
  have h23_lt : ∀ i : Fin 16, (t23 i).toNat < 16 := fun _ => tbl16M_lt16 _ _
  have h03_lt : ∀ i : Fin 16, (t03 i).toNat < 16 := fun _ => tbl16M_lt16 _ _
  have hstep : ∀ x : UInt8, x.toNat < 16 →
      tbl16M t03 x = tbl16M t3 (tbl16M t2 (tbl16M t1 (tbl16M t0 x))) := by
    intro x hx
    have h1 := tbl16M_lt16 t1 (tbl16M t0 x)
    rw [tbl16M_apply t03 x h03_lt hx]
    dsimp only [t03]
    rw [hu x, tbl16M_apply t01 x h01_lt hx]
    dsimp only [t01]
    rw [hu x, tbl16M_apply t23 _ h23_lt h1]
    dsimp only [t23]
    rw [hu]
  refine ⟨hstep s hs, ?_⟩
  rw [hstep e he, hf0, hf1, hf2, hf3]

-- Negative Counterexample 22: Without masking state IDs `< 16`, ARM64 `tbl`
-- silently clamps out-of-range index `16` to `0`, corrupting the DFA transition.
theorem hyperflex16_unmasked_ge16_unsound :
    let t0 : Fin 16 → UInt8 := fun _ => 16
    let t1 : Fin 16 → UInt8 := fun i => if i.val = 0 then 7 else 1
    tbl16 t1 (tbl16 t0 0) = 0 ∧ tbl16 t1 0 = 7 := by
  decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``asciiFoldMask_sound,
    ``asciiFoldMask_nonletter_unsound,
    ``neonPack64_bit_sound,
    ``neonPack64_wrong_weight_unsound,
    ``shrn4_lane_bit_sound,
    ``shrn4_nonmask_lane_unsound,
    ``countBatch_no_overflow_sound,
    ``countBatch_256_wraps_unsound,
    ``byteFindClass_sound,
    ``byteFindClass_hi256_trunc_unsound,
    ``byteFindNot4_sound,
    ``byteFindNot4_gt255_unsound,
    ``lemireTbl1_sound,
    ``lemireTbl1_collision_unsound,
    ``pmull_prefixXor64_sound,
    ``prefixXor64_escaped_quote_unsound,
    ``nibbleClass_sound,
    ``nibbleClass_bits256_unsound,
    ``teddy8_no_false_negatives_sound,
    ``teddy8_lo_only_collision_unsound,
    ``hyperflex16_assoc_sound,
    ``hyperflex16_unmasked_ge16_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.NeonBytes: audited {thms.length} theorems"

run_cmd auditAll

end Fire.NeonBytes
