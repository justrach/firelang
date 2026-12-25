import Std
import Lean

-- Upfront soundness proofs for runtime service extensions:
--   1. Disjoint op IDs, pure F32 SMT subset, and least-privilege capability masks
--      for F32.log (318), F32.bf16Bits (319), Store.base64Decode (322), and
--      Store.decodeImage (323).
--   2. Console.readLineStore 256 MiB doubling growth invariant and UInt64 overflow counterexample.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.SysServices

-- ==== Part A: Service Table Bijection & Least Privilege ====

def isExistingSysOp (op : Nat) : Bool :=
  (200 ≤ op && op ≤ 317) || op == 320 || op == 321

def isNewSysOp (op : Nat) : Bool :=
  op == 318 || op == 319 || op == 322 || op == 323

def isSysOp (op : Nat) : Bool :=
  200 ≤ op && op ≤ 323

def isPureF32 (op : Nat) : Bool :=
  (200 ≤ op && op ≤ 227 && op != 202 && op != 226) || op == 318 || op == 319

def serviceNeed (op : Nat) : Nat :=
  if op == 202 || op == 226 || (235 ≤ op && op ≤ 259) || op == 322 || op == 323 then 4096
  else if (200 ≤ op && op ≤ 227) || op == 318 || op == 319 then 0
  else if op == 228 then 4224
  else if op == 229 then 1024
  else if op == 230 then 4097
  else if op == 231 || op == 232 || op == 234 then 1
  else if op == 233 then 12288
  else if op == 260 || op == 262 || op == 265 || op == 266 || op == 267 then 4160
  else if op == 261 || op == 263 || op == 264 then 64
  else if op == 268 || op == 269 || op == 271 then 4100
  else if op == 270 then 4
  else if op == 273 then 6208
  else if op == 274 || op == 281 || op == 282 || op == 290 || op == 292 || op == 296 ||
          op == 300 || op == 306 || op == 308 || op == 309 || op == 311 || op == 317 ||
          op == 320 || op == 321 then 6144
  else if op == 276 then 2112
  else 2048

def serviceArity (op : Nat) : Nat :=
  if op == 318 || op == 319 then 1
  else if op == 322 || op == 323 then 3
  else if op == 200 || (207 ≤ op && op ≤ 210) || op == 212 || (214 ≤ op && op ≤ 217) ||
          (222 ≤ op && op ≤ 227) then 1
  else 2

def hasCap (mask bit : Nat) : Bool := (mask &&& bit) != 0

theorem new_ops_disjoint_from_existing (op : Nat) :
    !(isExistingSysOp op && isNewSysOp op) := by
  unfold isExistingSysOp isNewSysOp
  by_cases h1 : 200 ≤ op && op ≤ 317 <;>
  by_cases h2 : op == 320 <;>
  by_cases h3 : op == 321 <;>
  by_cases h4 : op == 318 <;>
  by_cases h5 : op == 319 <;>
  by_cases h6 : op == 322 <;>
  by_cases h7 : op == 323 <;>
  simp_all <;> omega

theorem syso_contiguous (op : Nat) :
    isSysOp op = (isExistingSysOp op || isNewSysOp op) := by
  unfold isSysOp isExistingSysOp isNewSysOp
  apply Bool.eq_iff_iff.mpr
  simp only [Bool.and_eq_true, Bool.or_eq_true, decide_eq_true_eq, beq_iff_eq]
  omega

theorem pure_f32_needs_no_caps (op : Nat) (hp : isPureF32 op = true) :
    serviceNeed op = 0 ∧ (serviceArity op = 1 ∨ serviceArity op = 2) := by
  unfold isPureF32 at hp
  simp only [Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq, bne_iff_ne, ne_eq] at hp
  have hneed : serviceNeed op = 0 := by
    unfold serviceNeed
    have hc1 : (op == 202 || op == 226 || (235 ≤ op && op ≤ 259) || op == 322 || op == 323) = false := by
      cases hb : (op == 202 || op == 226 || (235 ≤ op && op ≤ 259) || op == 322 || op == 323)
      · rfl
      · simp only [Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at hb; omega
    have hc2 : ((200 ≤ op && op ≤ 227) || op == 318 || op == 319) = true := by
      simp only [Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq]
      omega
    rw [hc1, hc2]; rfl
  have harity : serviceArity op = 1 ∨ serviceArity op = 2 := by
    unfold serviceArity
    have hnot : (op == 322 || op == 323) = false := by
      cases hb : (op == 322 || op == 323)
      · rfl
      · simp only [Bool.or_eq_true, beq_iff_eq] at hb; omega
    by_cases h1 : (op == 318 || op == 319) = true
    · simp only [h1, ↓reduceIte, true_or]
    · simp only [h1, Bool.false_eq_true, ↓reduceIte, hnot]
      split
      · exact Or.inl rfl
      · exact Or.inr rfl
  exact ⟨hneed, harity⟩

theorem least_privilege_new_ops :
    serviceNeed 318 = 0 ∧
    serviceNeed 319 = 0 ∧
    serviceNeed 322 = 4096 ∧
    serviceNeed 323 = 4096 ∧
    hasCap (serviceNeed 323) 64 = false ∧
    hasCap (serviceNeed 323) 4 = false := by
  decide

theorem new_ops_arity_le_8 :
    serviceArity 318 ≤ 8 ∧ serviceArity 319 ≤ 8 ∧
    serviceArity 322 ≤ 8 ∧ serviceArity 323 ≤ 8 := by
  decide

-- Negative counterexamples
theorem collision_at_320_unsound :
    isExistingSysOp 320 = true ∧ serviceNeed 320 = 6144 ∧ serviceNeed 323 = 4096 := by
  decide

theorem decode_image_without_store_unsound :
    hasCap 0 4096 = false ∧ hasCap (serviceNeed 323) 4096 = true := by
  decide

-- ==== Part B: Console.readLineStore 256 MiB Growth Invariant ====

def maxLineCap : Nat := 268435456

def growStep (ncap cap : Nat) : Nat :=
  if ncap < cap / 2 then ncap * 2 else cap

def growIter (steps ncap cap : Nat) : Nat :=
  match steps with
  | 0 => ncap
  | k + 1 => if ncap < cap then growIter k (growStep ncap cap) cap else ncap

theorem grow_strict_progress (ncap cap : Nat) (h1 : 1 ≤ ncap) (h2 : ncap < cap) :
    ncap < growStep ncap cap ∧ growStep ncap cap ≤ cap := by
  unfold growStep
  split <;> omega

theorem grow_no_u64_overflow (ncap cap : Nat) (hc : cap ≤ maxLineCap) (h2 : ncap < cap) :
    growStep ncap cap < 2 ^ 64 := by
  unfold growStep maxLineCap at *
  split <;> omega

theorem grow_reaches_cap_20 (cap : Nat) (hc : cap ≤ maxLineCap) :
    growIter 20 256 cap ≥ cap := by
  have hpow : ∀ k n, 1 ≤ n → growIter k n cap ≥ Nat.min (n * 2 ^ k) cap := by
    intro k
    induction k with
    | zero =>
      intro n _
      simp only [growIter, Nat.pow_zero, Nat.mul_one]
      exact Nat.min_le_left n cap
    | succ k ih =>
      intro n h1
      unfold growIter
      split
      · rename_i hlt
        have hg : growStep n cap ≥ Nat.min (n * 2) cap := by
          unfold growStep
          simp only [Nat.min_def]
          split <;> split <;> omega
        have hg1 : 1 ≤ growStep n cap := by unfold growStep; split <;> omega
        have hrec := ih (growStep n cap) hg1
        have hpos : 0 < 2 ^ k := Nat.pow_pos (by decide)
        have hstep : Nat.min (n * 2 ^ (k + 1)) cap ≤ Nat.min (growStep n cap * 2 ^ k) cap := by
          apply Nat.le_min.mpr
          constructor
          · by_cases hm : n * 2 ≤ cap
            · have hgn : n * 2 ≤ growStep n cap := by
                simp only [Nat.min_def, hm, ↓reduceIte] at hg; exact hg
              have h1' : n * 2 ^ (k + 1) = n * 2 * 2 ^ k := by
                rw [Nat.pow_succ, Nat.mul_right_comm, Nat.mul_assoc]
              exact Nat.le_trans (Nat.min_le_left _ _) (h1' ▸ Nat.mul_le_mul_right (2 ^ k) hgn)
            · have hgc : cap ≤ growStep n cap := by
                simp only [Nat.min_def, hm, ↓reduceIte] at hg; exact hg
              have hck : cap ≤ cap * 2 ^ k := Nat.le_mul_of_pos_right cap hpos
              exact Nat.le_trans (Nat.min_le_right _ _) (Nat.le_trans hck (Nat.mul_le_mul_right (2 ^ k) hgc))
          · exact Nat.min_le_right _ _
        exact Nat.le_trans hstep hrec
      · rename_i hge
        exact Nat.le_trans (Nat.min_le_right _ _) (by omega)
  have h20 := hpow 20 256 (by decide)
  have hbig : cap ≤ 256 * 2 ^ 20 := by
    unfold maxLineCap at hc
    have : 256 * 2 ^ 20 = 268435456 := by decide
    omega
  simp only [Nat.min_def] at h20
  split at h20 <;> omega

-- Negative counterexample: unchecked 64-bit doubling wraps to 0 at 2^63
theorem unchecked_u64_double_overflows :
    ((2 ^ 63) * 2) % (2 ^ 64) = 0 ∧ 0 < 2 ^ 63 := by
  decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``new_ops_disjoint_from_existing, ``syso_contiguous, ``pure_f32_needs_no_caps,
    ``least_privilege_new_ops, ``new_ops_arity_le_8,
    ``collision_at_320_unsound, ``decode_image_without_store_unsound,
    ``grow_strict_progress, ``grow_no_u64_overflow, ``grow_reaches_cap_20,
    ``unchecked_u64_double_overflows
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.SysServices: audited {thms.length} theorems"

run_cmd auditAll

end Fire.SysServices
