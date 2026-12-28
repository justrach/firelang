import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Lane and address model for simdMix8. The compiler checks a full span in
-- each slice before the emitter can use it. The source slices are immutable
-- and disjoint from the destination. The arithmetic is valid for any number
-- of terms, in particular for every arity accepted by the checker.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.SimdMix

def fits (len pos : UInt64) : Prop := 64 ≤ len ∧ pos ≤ len - 64

theorem fits_iff (len pos : UInt64) :
    fits len pos ↔ pos.toNat + 64 ≤ len.toNat := by
  have := len.toNat_lt
  simp only [fits, UInt64.le_iff_toNat_le, UInt64.toNat_sub, UInt64.toNat_ofNat]
  omega

/-- The same guard protects every input load and the output store. -/
theorem address_sound {len pos : UInt64} (ok : fits len pos) (j : Fin 64) :
    (pos + UInt64.ofNat j.val).toNat = pos.toNat + j.val ∧
    pos + UInt64.ofNat j.val < len := by
  have := (fits_iff len pos).mp ok
  have bound := len.toNat_lt
  simp only [UInt64.lt_iff_toNat_lt, UInt64.toNat_add, UInt64.toNat_ofNat']
  omega

/-- Each 16-byte group widens into low and high halves of eight lanes. -/
def lane (p : Fin 4 × Fin 2 × Fin 8) : Fin 64 :=
  ⟨16 * p.1.val + 8 * p.2.1.val + p.2.2.val, by omega⟩

theorem lane_layout : Function.Injective lane ∧ Function.Surjective lane := by
  constructor
  · rintro ⟨g, h, i⟩ ⟨g', h', i'⟩ heq
    simp only [lane, Fin.ext_iff] at heq
    simp only [Prod.mk.injEq, Fin.ext_iff]
    omega
  · intro j
    refine ⟨(⟨j.val / 16, by omega⟩, ⟨j.val / 8 % 2, by omega⟩,
              ⟨j.val % 8, by omega⟩), ?_⟩
    apply Fin.ext
    simp only [lane]
    omega

structure Term where
  bytes : Nat → UInt8
  len : UInt64
  pos : UInt64
  weight : UInt64

def product (j : Fin 64) (t : Term) : Nat :=
  (t.bytes (t.pos.toNat + j.val)).toNat * t.weight.toNat

def mac (j : Fin 64) (acc : UInt16) (t : Term) : UInt16 :=
  let x := t.bytes (t.pos + UInt64.ofNat j.val).toNat
  acc + x.toUInt16 * t.weight.toUInt16

/-- Truncating each coefficient before multiplication and wrapping each
    16-bit multiply and addition gives the low halfword of the full sum. -/
theorem accumulate_sound (ts : List Term) (j : Fin 64) (acc : UInt16)
    (ok : ∀ t ∈ ts, fits t.len t.pos) :
    (ts.foldl (mac j) acc).toNat =
      (acc.toNat + (ts.map (product j)).sum) % 2 ^ 16 := by
  induction ts generalizing acc with
  | nil => simp [Nat.mod_eq_of_lt acc.toNat_lt]
  | cons t ts ih =>
    have h := (address_sound (ok t (by simp)) j).1
    rw [List.foldl_cons, ih _ (fun x hx => ok x (List.mem_cons_of_mem t hx))]
    simp only [mac, product, List.map_cons, List.sum_cons, h, UInt16.toNat_add,
      UInt16.toNat_mul, UInt8.toNat_toUInt16, UInt64.toNat_toUInt16,
      Nat.mul_mod_mod, Nat.add_mod_mod, Nat.mod_add_mod, Nat.add_assoc]

/-- UMLAL consumes a byte coefficient. A second, widened halfword MLA
    supplies bits 8..15 when the original coefficient is at least 256. -/
theorem arm_split_mac_sound (x : UInt8) (acc : UInt16) (weight : UInt64) :
    let lo := acc + x.toUInt16 * (weight &&& 255).toUInt16
    (if 256 ≤ weight then lo + x.toUInt16 * (weight &&& 0xff00).toUInt16 else lo) =
      acc + x.toUInt16 * weight.toUInt16 := by
  dsimp only
  split
  · rw [UInt16.add_assoc, ← UInt16.mul_add]
    have masks (w : BitVec 16) : (w &&& 255) + (w &&& 0xff00) = w := by
      have disjoint : (w &&& 255) &&& (w &&& 0xff00) = 0 := by
        rw [← BitVec.and_assoc, BitVec.and_comm (w &&& 255) w,
            ← BitVec.and_assoc, BitVec.and_self, BitVec.and_assoc,
            show (255 : BitVec 16) &&& 0xff00 = 0 by decide]
        exact BitVec.and_zero
      rw [BitVec.add_eq_or_of_and_eq_zero _ _ disjoint, ← BitVec.and_or_distrib_left,
          show (255 : BitVec 16) ||| 0xff00 = BitVec.allOnes 16 by decide,
          BitVec.and_allOnes]
    have splitWeight : (weight &&& 255).toUInt16 + (weight &&& 0xff00).toUInt16 =
        weight.toUInt16 := by
      rw [← UInt16.toBitVec_inj, UInt16.toBitVec_add, UInt64.toUInt16_and,
          UInt64.toUInt16_and, UInt16.toBitVec_and, UInt16.toBitVec_and]
      exact masks weight.toUInt16.toBitVec
    rw [splitWeight]
  · rename_i small
    have lt : weight.toNat < 2 ^ 8 := by
      rw [UInt64.le_iff_toNat_le] at small
      exact Nat.lt_of_not_ge small
    have low : weight &&& 255 = weight := by
      rw [← UInt64.toNat_inj, UInt64.toNat_and]
      exact (Nat.and_two_pow_sub_one_eq_mod weight.toNat 8).trans (Nat.mod_eq_of_lt lt)
    rw [low]

def narrow (x : UInt16) (shift : Fin 16) : UInt8 :=
  (x >>> UInt16.ofNat shift.val).toUInt8

/-- Divide the wrapped accumulator by the specified power of two, then
    store the low byte. Shift zero leaves all bits in place before narrowing. -/
theorem narrow_sound (x : UInt16) (shift : Fin 16) :
    (narrow x shift).toNat = x.toNat / 2 ^ shift.val % 256 := by
  have hs : shift.val < 2 ^ 16 := by omega
  simp only [narrow, UInt16.toNat_toUInt8, UInt16.toNat_shiftRight,
    UInt16.toNat_ofNat', Nat.mod_eq_of_lt hs, Nat.mod_eq_of_lt shift.isLt,
    Nat.shiftRight_eq_div_pow]

/-- One output lane, including the broadcast of the low 16 bits of the bias. -/
theorem mix_sound (ts : List Term) (bias : UInt64) (shift : Fin 16) (j : Fin 64)
    (ok : ∀ t ∈ ts, fits t.len t.pos) :
    (narrow (ts.foldl (mac j) bias.toUInt16) shift).toNat =
      ((bias.toNat + (ts.map (product j)).sum) % 65536) / 2 ^ shift.val % 256 := by
  rw [narrow_sound, accumulate_sound ts j bias.toUInt16 ok,
      UInt64.toNat_toUInt16, Nat.mod_add_mod]

/-- SSE2's PACKUSWB saturates signed 16-bit numbers to unsigned bytes.
    The mask makes the input a nonnegative number at most 255. -/
def packuswb (x : UInt16) : Nat := if x.toNat < 32768 then min x.toNat 255 else 0

theorem masked_pack_sound (x : UInt16) :
    packuswb (x &&& 255) = x.toUInt8.toNat := by
  have h : (x &&& 255).toNat = x.toNat % 2 ^ 8 := by
    rw [UInt16.toNat_and, ← Nat.and_two_pow_sub_one_eq_mod]
    rfl
  rw [packuswb, h, UInt16.toNat_toUInt8, ite_eq_left (by omega), Nat.min_eq_left (by omega)]

theorem unmasked_pack_unsound :
    packuswb 256 = 255 ∧ (256 : UInt16).toUInt8 = 0 := by
  decide

theorem weight_byte_unsound :
    let t : Term := ⟨fun _ => 255, 64, 0, 256⟩
    narrow (mac 0 0 t) 8 = 255 ∧
    narrow (mac 0 0 { t with weight := t.weight.toUInt8.toUInt64 }) 8 = 0 := by
  decide

theorem saturating_add_unsound :
    let t : Term := ⟨fun _ => 1, 64, 0, 1⟩
    narrow (mac 0 65535 t) 8 = 0 ∧ narrow 65535 8 = 255 := by
  decide

theorem wrapped_end_unsound :
    let pos : UInt64 := 18446744073709551615
    pos + 64 ≤ 64 ∧ ¬ fits 64 pos := by
  unfold fits
  decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``fits_iff, ``address_sound, ``lane_layout, ``accumulate_sound,
    ``arm_split_mac_sound, ``narrow_sound, ``mix_sound, ``masked_pack_sound,
    ``unmasked_pack_unsound,
    ``weight_byte_unsound, ``saturating_add_unsound, ``wrapped_end_unsound]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.SimdMix: audited {thms.length} theorems"

run_cmd auditAll

end Fire.SimdMix
