import Std
import Lean

-- Upfront soundness proofs for pure checked Fire codecs in runtime/sys_codec.fire:
--   1. F32.bf16Bits: IEEE-754 round-to-nearest-even f32 -> bf16 with quiet-NaN preservation
--   2. Store.base64Decode: strict RFC 4648 base64 decoder with canonical pad-bit checks
set_option autoImplicit false
set_option warningAsError true

namespace Fire.SysCodec

-- ==== Part A: F32.bf16Bits (IEEE-754 RNE f32 -> bf16, exact 32-bit Nat model) ====

def isF32NaN (u : Nat) : Bool :=
  ((u / 8388608) % 256 == 255) && (u % 8388608 != 0)

def isBf16NaN (h : Nat) : Bool :=
  ((h / 128) % 256 == 255) && (h % 128 != 0)

def f32ToBf16 (u : Nat) : Nat :=
  let x := u % 4294967296
  let exp := (x / 8388608) % 256
  let mant := x % 8388608
  if exp == 255 && mant != 0 then
    ((x / 65536) ||| 64) % 65536
  else
    let bias := 32767 + ((x / 65536) % 2)
    ((x + bias) / 65536) % 65536

theorem bf16_nan_stays_nan (u : Nat) (hu : u < 4294967296) (h : isF32NaN u = true) :
    isBf16NaN (f32ToBf16 u) = true ∧ ((f32ToBf16 u) / 64) % 2 = 1 := by
  unfold isF32NaN at h
  simp only [Bool.and_eq_true, beq_iff_eq, bne_iff_ne, ne_eq] at h
  have hmod : u % 4294967296 = u := Nat.mod_eq_of_lt hu
  have hbit6 : ∀ a : Nat,
      ((a ||| 64) / 64) % 2 = 1 ∧ (a ||| 64) / 128 = a / 128 := by
    intro a
    constructor
    · have := Nat.testBit_or a 64 6
      simp only [Nat.testBit_eq_decide_div_mod_eq, show 2 ^ 6 = 64 by decide,
                 show 64 / 64 % 2 = 1 by decide, decide_true, Bool.or_true,
                 decide_eq_true_eq] at this
      exact this
    · apply Nat.eq_of_testBit_eq
      intro i
      rw [show (a ||| 64) / 128 = (a ||| 64) >>> 7 by rw [Nat.shiftRight_eq_div_pow],
          show a / 128 = a >>> 7 by rw [Nat.shiftRight_eq_div_pow]]
      rw [Nat.testBit_shiftRight, Nat.testBit_shiftRight, Nat.testBit_or]
      have : Nat.testBit 64 (7 + i) = false := by
        rw [Nat.testBit_eq_decide_div_mod_eq]
        have hpow : 64 < 2 ^ (7 + i) := by
          have : 2 ^ 7 ≤ 2 ^ (7 + i) := Nat.pow_le_pow_right (by decide) (by omega)
          have : 2 ^ 7 = 128 := by decide
          omega
        rw [Nat.div_eq_of_lt hpow]; decide
      rw [this, Bool.or_false]
  have ⟨hb1, hb2⟩ := hbit6 (u / 65536)
  unfold isBf16NaN f32ToBf16
  simp only [hmod]
  have hcond : ((u / 8388608) % 256 == 255 && u % 8388608 != 0) = true := by
    simp [h.1, h.2]
  simp only [hcond, ↓reduceIte, Bool.and_eq_true, beq_iff_eq, bne_iff_ne, ne_eq]
  have hlt : (u / 65536) ||| 64 < 65536 := by
    have : ((u / 65536) ||| 64) / 128 < 512 := by rw [hb2]; omega
    omega
  rw [Nat.mod_eq_of_lt hlt]
  refine ⟨⟨?_, ?_⟩, hb1⟩ <;> omega

theorem bf16_inf_preserved :
    f32ToBf16 0x7F800000 = 0x7F80 ∧ f32ToBf16 0xFF800000 = 0xFF80 := by
  decide

theorem bf16_zero_preserved :
    f32ToBf16 0x00000000 = 0x0000 ∧ f32ToBf16 0x80000000 = 0x8000 := by
  decide

theorem bf16_sign_preserved (u : Nat) (hu : u < 4294967296) (h : isF32NaN u = false) :
    f32ToBf16 u / 32768 = u / 2147483648 := by
  unfold isF32NaN at h
  have hnotnan : ¬((u / 8388608) % 256 = 255 ∧ u % 8388608 ≠ 0) := by
    intro ⟨he, hm⟩
    simp [he, hm] at h
  have hmod : u % 4294967296 = u := Nat.mod_eq_of_lt hu
  unfold f32ToBf16
  simp only [hmod]
  have hcond : ((u / 8388608) % 256 == 255 && u % 8388608 != 0) = false := by
    cases hb : ((u / 8388608) % 256 == 255 && u % 8388608 != 0)
    · rfl
    · simp only [Bool.and_eq_true, beq_iff_eq, bne_iff_ne, ne_eq] at hb
      exact absurd hb hnotnan
  simp only [hcond, Bool.false_eq_true, ↓reduceIte]
  have hlt : (u + (32767 + u / 65536 % 2)) / 65536 < 65536 := by
    have : u ≤ 0xFF800000 := by omega
    omega
  rw [Nat.mod_eq_of_lt hlt]
  by_cases hs : u < 2147483648
  · have hhi : u ≤ 0x7F800000 := by omega
    omega
  · have hhi : u ≤ 0xFF800000 := by omega
    omega

theorem bf16_rne_tie_to_even (u : Nat) (hu : u < 4294967296) (hnan : isF32NaN u = false)
    (htie : u % 65536 = 32768) :
    f32ToBf16 u =
      if (u / 65536) % 2 = 0 then u / 65536
      else (u / 65536 + 1) % 65536 := by
  unfold isF32NaN at hnan
  have hmod : u % 4294967296 = u := Nat.mod_eq_of_lt hu
  unfold f32ToBf16
  simp only [hmod, hnan, Bool.false_eq_true, ↓reduceIte]
  split <;> omega

-- Negative counterexamples
theorem naive_trunc_corrupts_nan :
    (0x7F800001 / 65536) % 65536 = 0x7F80 ∧
    isBf16NaN ((0x7F800001 / 65536) % 65536) = false ∧
    f32ToBf16 0x7F800001 = 0x7FC0 ∧
    isBf16NaN (f32ToBf16 0x7F800001) = true := by
  decide

theorem naive_roundup_breaks_tie_even :
    ((0x3F808000 + 0x8000) / 65536) % 65536 = 0x3F81 ∧
    f32ToBf16 0x3F808000 = 0x3F80 ∧
    f32ToBf16 0x3F818000 = 0x3F82 := by
  decide

-- ==== Part B: Store.base64Decode (RFC 4648 strict decoder) ====

def b64Char (v : Nat) : Nat :=
  let x := v % 64
  if x < 26 then 65 + x
  else if x < 52 then 71 + x
  else if x < 62 then x - 4
  else if x = 62 then 43
  else 47

def b64Val (c : Nat) : Option Nat :=
  if 65 ≤ c ∧ c ≤ 90 then some (c - 65)
  else if 97 ≤ c ∧ c ≤ 122 then some (c - 71)
  else if 48 ≤ c ∧ c ≤ 57 then some (c + 4)
  else if c = 43 then some 62
  else if c = 47 then some 63
  else none

-- Arithmetic (shift-free) form matches the bit shifts on disjoint 6-bit and 8-bit fields.
def encode3 (b0 b1 b2 : Nat) : Nat × Nat × Nat × Nat :=
  let t := (b0 % 256) * 65536 + (b1 % 256) * 256 + (b2 % 256)
  (b64Char (t / 262144), b64Char (t / 4096), b64Char (t / 64), b64Char t)

def encode2 (b0 b1 : Nat) : Nat × Nat × Nat × Nat :=
  let t := (b0 % 256) * 65536 + (b1 % 256) * 256
  (b64Char (t / 262144), b64Char (t / 4096), b64Char (t / 64), 61)

def encode1 (b0 : Nat) : Nat × Nat × Nat × Nat :=
  let t := (b0 % 256) * 65536
  (b64Char (t / 262144), b64Char (t / 4096), 61, 61)

def decode4 (c0 c1 c2 c3 : Nat) (isLast : Bool) : Option (List Nat) :=
  match b64Val c0, b64Val c1 with
  | some v0, some v1 =>
    if c2 == 61 then
      if !isLast || c3 != 61 || v1 % 16 != 0 then none
      else
        let t := v0 * 262144 + v1 * 4096
        some [(t / 65536) % 256]
    else
      match b64Val c2 with
      | none => none
      | some v2 =>
        if c3 == 61 then
          if !isLast || v2 % 4 != 0 then none
          else
            let t := v0 * 262144 + v1 * 4096 + v2 * 64
            some [(t / 65536) % 256, (t / 256) % 256]
        else
          match b64Val c3 with
          | none => none
          | some v3 =>
            let t := v0 * 262144 + v1 * 4096 + v2 * 64 + v3
            some [(t / 65536) % 256, (t / 256) % 256, t % 256]
  | _, _ => none

theorem b64_val_char_left_inv (x : Nat) (hx : x < 64) :
    b64Val (b64Char x) = some x := by
  have : ∀ i : Fin 64, b64Val (b64Char i.val) = some i.val := by decide
  exact this ⟨x, hx⟩

theorem b64_char_ne_pad (x : Nat) (hx : x < 64) : b64Char x ≠ 61 := by
  have : ∀ i : Fin 64, b64Char i.val ≠ 61 := by decide
  exact this ⟨x, hx⟩

theorem b64_char_mod64 (x : Nat) : b64Char x = b64Char (x % 64) := by
  simp only [b64Char, Nat.mod_mod]

theorem b64_roundtrip_3 (b0 b1 b2 : Nat) (hb0 : b0 < 256) (hb1 : b1 < 256) (hb2 : b2 < 256)
    (isLast : Bool) :
    let (c0, c1, c2, c3) := encode3 b0 b1 b2
    decode4 c0 c1 c2 c3 isLast = some [b0, b1, b2] := by
  have m0 : b0 % 256 = b0 := Nat.mod_eq_of_lt hb0
  have m1 : b1 % 256 = b1 := Nat.mod_eq_of_lt hb1
  have m2 : b2 % 256 = b2 := Nat.mod_eq_of_lt hb2
  unfold encode3
  dsimp only
  simp only [m0, m1, m2]
  let t := b0 * 65536 + b1 * 256 + b2
  change decode4 (b64Char (t / 262144)) (b64Char (t / 4096))
      (b64Char (t / 64)) (b64Char t) isLast = some [b0, b1, b2]
  rw [b64_char_mod64 (t / 262144), b64_char_mod64 (t / 4096),
      b64_char_mod64 (t / 64), b64_char_mod64 t]
  unfold decode4
  rw [b64_val_char_left_inv _ (by omega), b64_val_char_left_inv _ (by omega)]
  have np2 : (b64Char ((t / 64) % 64) == 61) = false := by
    simp [b64_char_ne_pad ((t / 64) % 64) (Nat.mod_lt _ (by decide))]
  rw [np2]
  simp only [Bool.false_eq_true, ↓reduceIte]
  rw [b64_val_char_left_inv _ (by omega)]
  have np3 : (b64Char (t % 64) == 61) = false := by
    simp [b64_char_ne_pad (t % 64) (Nat.mod_lt _ (by decide))]
  rw [np3]
  simp only [Bool.false_eq_true, ↓reduceIte]
  rw [b64_val_char_left_inv _ (by omega)]
  dsimp only
  have hrec : (t / 262144) % 64 * 262144 + (t / 4096) % 64 * 4096 +
              (t / 64) % 64 * 64 + t % 64 = t := by omega
  rw [hrec]
  congr 1
  simp only [List.cons.injEq, and_true]
  omega

theorem b64_roundtrip_2 (b0 b1 : Nat) (hb0 : b0 < 256) (hb1 : b1 < 256) :
    let (c0, c1, c2, c3) := encode2 b0 b1
    decode4 c0 c1 c2 c3 true = some [b0, b1] := by
  have m0 : b0 % 256 = b0 := Nat.mod_eq_of_lt hb0
  have m1 : b1 % 256 = b1 := Nat.mod_eq_of_lt hb1
  unfold encode2
  dsimp only
  simp only [m0, m1]
  let t := b0 * 65536 + b1 * 256
  change decode4 (b64Char (t / 262144)) (b64Char (t / 4096))
      (b64Char (t / 64)) 61 true = some [b0, b1]
  rw [b64_char_mod64 (t / 262144), b64_char_mod64 (t / 4096), b64_char_mod64 (t / 64)]
  unfold decode4
  rw [b64_val_char_left_inv _ (by omega), b64_val_char_left_inv _ (by omega)]
  have np2 : (b64Char ((t / 64) % 64) == 61) = false := by
    simp [b64_char_ne_pad ((t / 64) % 64) (Nat.mod_lt _ (by decide))]
  rw [np2]
  simp only [Bool.false_eq_true, ↓reduceIte]
  rw [b64_val_char_left_inv _ (by omega)]
  have hpad : ((t / 64) % 64) % 4 = 0 := by omega
  simp only [beq_self_eq_true, hpad, bne_self_eq_false, Bool.not_true, Bool.false_or,
             Bool.false_eq_true, ↓reduceIte]
  have hrec : (t / 262144) % 64 * 262144 + (t / 4096) % 64 * 4096 +
              (t / 64) % 64 * 64 = t := by omega
  rw [hrec]
  congr 1
  simp only [List.cons.injEq, and_true]
  omega

theorem b64_roundtrip_1 (b0 : Nat) (hb0 : b0 < 256) :
    let (c0, c1, c2, c3) := encode1 b0
    decode4 c0 c1 c2 c3 true = some [b0] := by
  have m0 : b0 % 256 = b0 := Nat.mod_eq_of_lt hb0
  unfold encode1
  dsimp only
  simp only [m0]
  let t := b0 * 65536
  change decode4 (b64Char (t / 262144)) (b64Char (t / 4096)) 61 61 true = some [b0]
  rw [b64_char_mod64 (t / 262144), b64_char_mod64 (t / 4096)]
  unfold decode4
  rw [b64_val_char_left_inv _ (by omega), b64_val_char_left_inv _ (by omega)]
  have hpad : ((t / 4096) % 64) % 16 = 0 := by omega
  simp only [beq_self_eq_true, bne_self_eq_false, hpad, Bool.not_true, Bool.or_false,
             Bool.false_eq_true, ↓reduceIte]
  have hrec : (t / 262144) % 64 * 262144 + (t / 4096) % 64 * 4096 = t := by omega
  rw [hrec]
  congr 1
  simp only [List.cons.injEq, and_true]
  omega

def decodeBlocks : List (Nat × Nat × Nat × Nat) → Option (List Nat)
  | [] => some []
  | [(c0, c1, c2, c3)] => decode4 c0 c1 c2 c3 true
  | (c0, c1, c2, c3) :: rest =>
    match decode4 c0 c1 c2 c3 false, decodeBlocks rest with
    | some xs, some ys => some (xs ++ ys)
    | _, _ => none

theorem decode4_len_le_3 (c0 c1 c2 c3 : Nat) (isLast : Bool) (xs : List Nat)
    (h : decode4 c0 c1 c2 c3 isLast = some xs) : xs.length ≤ 3 := by
  unfold decode4 at h
  cases h0 : b64Val c0 with
  | none => simp [h0] at h
  | some v0 =>
    cases h1 : b64Val c1 with
    | none => simp [h0, h1] at h
    | some v1 =>
      simp only [h0, h1] at h
      by_cases hc2 : c2 == 61
      · simp [hc2] at h
        rw [← h.2]; simp
      · simp [hc2] at h
        cases hv2 : b64Val c2 with
        | none => simp [hv2] at h
        | some v2 =>
          by_cases hc3 : c3 = 61
          · simp [hv2, hc3] at h
            rw [← h.2]; simp
          · simp [hv2, hc3] at h
            cases hv3 : b64Val c3 with
            | none => simp [hv3] at h
            | some v3 =>
              simp [hv3] at h
              rw [← h]; simp

theorem b64_decoded_len_bound (blocks : List (Nat × Nat × Nat × Nat)) (out : List Nat)
    (h : decodeBlocks blocks = some out) : out.length ≤ blocks.length * 3 := by
  induction blocks generalizing out with
  | nil => simp [decodeBlocks] at h; subst h; decide
  | cons b rest ih =>
    rcases b with ⟨c0, c1, c2, c3⟩
    cases rest with
    | nil =>
      simp only [decodeBlocks] at h
      have := decode4_len_le_3 c0 c1 c2 c3 true out h
      simpa using this
    | cons b2 rest2 =>
      simp only [decodeBlocks] at h
      cases hd : decode4 c0 c1 c2 c3 false with
      | none => simp [hd] at h
      | some xs =>
        cases hr : decodeBlocks (b2 :: rest2) with
        | none => simp [hd, hr] at h
        | some ys =>
          simp [hd, hr] at h
          subst h
          have h1 := decode4_len_le_3 c0 c1 c2 c3 false xs hd
          have h2 := ih ys hr
          simp only [List.length_append, List.length_cons] at h2 ⊢
          omega

-- Negative counterexamples: non-alphabet, non-canonical pad bits, mid-stream pad
theorem reject_invalid_char : decode4 33 65 65 65 true = none := by decide
theorem reject_noncanonical_pad2 : decode4 65 66 61 61 true = none := by decide
theorem reject_noncanonical_pad1 : decode4 65 65 66 61 true = none := by decide
theorem reject_midstream_pad : decode4 65 65 61 61 false = none := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``bf16_nan_stays_nan, ``bf16_inf_preserved, ``bf16_zero_preserved,
    ``bf16_sign_preserved, ``bf16_rne_tie_to_even,
    ``naive_trunc_corrupts_nan, ``naive_roundup_breaks_tie_even,
    ``b64_val_char_left_inv, ``b64_char_ne_pad, ``b64_char_mod64,
    ``b64_roundtrip_3, ``b64_roundtrip_2, ``b64_roundtrip_1,
    ``decode4_len_le_3, ``b64_decoded_len_bound,
    ``reject_invalid_char, ``reject_noncanonical_pad2,
    ``reject_noncanonical_pad1, ``reject_midstream_pad
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.SysCodec: audited {thms.length} theorems"

run_cmd auditAll

end Fire.SysCodec
