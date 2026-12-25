import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

/-!
# Float operations: one rounding per operation, and only instructions of the target's level

`xloop.fire` compiles `Float.add(x, Float.mul(y, z))` in a loop (`xlEI`), and `m[i] := m[i] + s * a[i]` for four vectors
at a time (`xlAP`, `xlAxpyLoop`; on ARM64 `neEA` and `nbAx` in `neon.fire`). `bytebuf.fire` (`xFlr`) has `Float.floor`. The rules:

1. The product is rounded, and then the sum, whatever form the code has. So vectors give the same bits as the loop that
   does one element after the other, and as the code of a function without a loop. A fused multiply-add rounds once.
2. `floor(x)` is `trunc(x)`, minus 1 if that is above `x`.
3. An instruction after SSE2 is chosen by the level of the target (`cell(9)`, x86-64-v3) and not by its system.
4. The operands of the vectors have the order of the source. An operation on two NaNs has the left one as its result, so
   neither the sum nor the product may be turned round.

A finite Float is an integer times a power of two here. Aliasing of the two slices is not part of this model: a test at
run time (`B` in `xlAxpyLoop`) keeps the vectors to slices that do not overlap in a bad way.
-/

set_option autoImplicit false
set_option warningAsError true

namespace Fire.FloatRound

/-- The nearest integer with at most 53 significant bits, and with the even one of two at the same distance. -/
def roundNat (n : Nat) : Nat :=
  let unit := 2 ^ (Nat.log2 n + 1 - 53)
  let q := n / unit
  let r := n % unit
  if unit < 2 * r ∨ (2 * r = unit ∧ q % 2 = 1) then (q + 1) * unit else q * unit

/-- `x`, `s * a` and the sum are integers times one power of two, so rounding to 53 bits is `roundNat` with a sign. -/
def round : Int → Int
  | .ofNat n => roundNat n
  | .negSucc n => -(roundNat (n + 1) : Int)

/-- MULSD and ADDSD, or VMULPD and VADDPD in one lane. -/
def twice (x p : Int) : Int := round (x + round p)

/-- VFMADD231SD or VFMADD231PD. -/
def once (x p : Int) : Int := round (x + p)

/-- The Float nearest to 1/10, times 2^55. -/
def tenth : Int := 3602879701896397

theorem tenth_is_nearest : 2 * (10 * tenth - 2 ^ 55).natAbs < 10 ∧ round tenth = tenth := by decide

/-- `0.1 * 10 - 1` is 0 with two roundings, as IEEE 754 has it for `x * y + a`, but 2^-54 with one. -/
theorem fused_unsound : twice (-(2 ^ 55)) (tenth * 10) = 0 ∧ once (-(2 ^ 55)) (tenth * 10) = 2 := by decide

/-! ## Vectors -/

variable {α : Type}

def store (m : Nat → α) (i : Nat) (v : α) : Nat → α := fun j => if j = i then v else m j

/-- `n` rounds of the loop: `m[i] := f(m[i], a[i])`, `i := i + 1`. -/
def scalar (f : α → α → α) (a : Nat → α) : Nat → Nat → (Nat → α) → Nat → α
  | 0, _, m => m
  | n + 1, i, m => scalar f a n (i + 1) (store m i (f (m i) (a i)))

/-- `w` lanes are loaded, computed with `f` and stored. -/
def lanes (f : α → α → α) (a : Nat → α) (w i : Nat) (m : Nat → α) : Nat → α :=
  fun j => if i ≤ j ∧ j < i + w then f (m j) (a j) else m j

theorem lanes_sound (f : α → α → α) (a : Nat → α) (w : Nat) :
    ∀ i m, lanes f a w i m = scalar f a w i m := by
  induction w with
  | zero =>
    intro i m; funext j
    simp only [lanes, scalar]
    split
    · omega
    · rfl
  | succ w ih =>
    intro i m; funext j
    rw [scalar, ← ih]
    simp only [lanes, store]
    by_cases h : j = i
    · subst h
      have k : ¬(j + 1 ≤ j ∧ j < j + 1 + w) := by omega
      have t : j ≤ j ∧ j < j + (w + 1) := by omega
      simp [k, t]
    · by_cases k : i + 1 ≤ j ∧ j < i + 1 + w
      · have t : i ≤ j ∧ j < i + (w + 1) := by omega
        simp [h, k, t]
      · have t : ¬(i ≤ j ∧ j < i + (w + 1)) := by omega
        simp [h, k, t]

/-- `k` blocks of `w` lanes that compute `g`, then `rest` single rounds that compute `f`. -/
def wide (g f : α → α → α) (a : Nat → α) (w rest : Nat) : Nat → Nat → (Nat → α) → Nat → α
  | 0, i, m => scalar f a rest i m
  | k + 1, i, m => wide g f a w rest k (i + w) (lanes g a w i m)

theorem scalar_add (f : α → α → α) (a : Nat → α) (n p : Nat) :
    ∀ i m, scalar f a (n + p) i m = scalar f a p (i + n) (scalar f a n i m) := by
  induction n with
  | zero => intro i m; simp [scalar]
  | succ n ih =>
    intro i m
    rw [Nat.succ_add, scalar, ih, scalar, Nat.add_right_comm i 1 n, Nat.add_assoc i n 1]

/-- Any width, any number of blocks, any operation, so any rounding: the result is that of the plain loop. -/
theorem wide_sound (f : α → α → α) (a : Nat → α) (w rest k : Nat) :
    ∀ i m, wide f f a w rest k i m = scalar f a (k * w + rest) i m := by
  induction k with
  | zero => intro i m; simp [wide]
  | succ k ih =>
    intro i m
    rw [wide, ih, lanes_sound, ← scalar_add]
    congr 1
    rw [Nat.succ_mul]; omega

/-- With a fused operation in the lanes only, an element depends on whether it is in a block or in the rest. -/
theorem wide_fused_unsound :
    wide (fun x v => once x (v * 10)) (fun x v => twice x (v * 10)) (fun _ => tenth) 1 1 1 0 (fun _ => -(2 ^ 55)) 0
      ≠ scalar (fun x v => twice x (v * 10)) (fun _ => tenth) 2 0 (fun _ => -(2 ^ 55)) 0 := by decide

/-! ## The order of the operands -/

/-- What the source has. `t % 2 = 1`: `k * b`, not `b * k`. `t / 2 = 1`: the product is the left term of the sum. -/
def source (mul add : α → α → α) (t : Nat) (k b c : α) : α :=
  let p := if t % 2 = 1 then mul k b else mul b k
  if t / 2 = 1 then add p c else add c p

/-- `xlAP`: `k` is in xmm0 and `b` is loaded into xmm1. The product goes to xmm(1 + t % 2), `c` to the other one of xmm1 and
xmm2, and the sum to the one that has the left term. Each instruction writes over its left operand. -/
def code (mul add : α → α → α) (t : Nat) (k b c : α) : α :=
  let (r1, r2) := if t % 2 = 1 then (c, mul k b) else (mul b k, c)
  if t % 3 = 0 then add r2 r1 else add r1 r2

theorem order_sound (mul add : α → α → α) (t : Nat) (h : t < 4) (k b c : α) :
    code mul add t k b c = source mul add t k b c := by
  match t, h with
  | 0, _ | 1, _ | 2, _ | 3, _ => rfl

/-- `none` is a number and `some n` the NaN with payload `n`; the left of two NaNs stays. -/
def nan (x y : Option Nat) : Option Nat := x <|> y

/-- One order for all four sources, as the vectors had it: `c + b * k` keeps the NaN of `c`, but `k * b + c` that of `k`. -/
theorem one_order_unsound :
    code nan nan 0 (some 1) (some 3) (some 2) = some 2 ∧ source nan nan 3 (some 1) (some 3) (some 2) = some 1 := by decide

/-- With at most one NaN the order does not matter, so ordinary numbers do not show the fault. -/
theorem order_needs_two_nans (x : Option Nat) : nan x none = nan none x := by cases x <;> rfl

/-! ## Floor -/

/-- CVTTSD2SI, UCOMISD and SBB for `x = n / d`. -/
def floorCode (n d : Int) : Int := n.tdiv d - (if n < n.tdiv d * d then 1 else 0)

theorem floor_sound (n d : Int) (h : 0 < d) : floorCode n d = n.fdiv d := by
  have e : n.fdiv d = n / d := Int.fdiv_eq_ediv_of_nonneg n (Int.le_of_lt h)
  rw [e, floorCode, Int.tdiv_eq_ediv]
  have q := Int.mul_ediv_add_emod n d
  have r := Int.emod_nonneg n (Int.ne_of_gt h)
  have s : d.sign = 1 := Int.sign_eq_one_of_pos h
  have c : d * (n / d) = n / d * d := Int.mul_comm _ _
  by_cases t : 0 ≤ n ∨ d ∣ n
  · have g : ¬n < n / d * d := by omega
    simp [t, g]
  · have u : (n / d + 1) * d = n / d * d + d := by rw [Int.add_mul, Int.one_mul]
    have l := Int.emod_lt_of_pos n h
    have g : n < (n / d + 1) * d := by omega
    simp [t, s, g]

/-- Without the comparison, -1/2 would become 0. -/
theorem trunc_unsound : (-1 : Int).tdiv 2 ≠ (-1 : Int).fdiv 2 := by decide

/-! ## Levels -/

inductive Feature | sse2 | sse41 | avx | avx2 | bmi | popcnt | fma
  deriving DecidableEq

structure Target where
  windows : Bool
  v3 : Bool

/-- What every CPU has on which a program for this target runs: the start of a v3 program asks for the rest (`xCpu`). -/
def has (t : Target) : Feature → Bool
  | .sse2 => true
  | .fma => false
  | _ => t.v3

inductive Site | operation | vectors | floor | countZeros | bitScan

/-- `cell(9)` decides. Without v3 a scan of bits is an ordinary loop. -/
def needs (t : Target) : Site → List Feature
  | .operation => if t.v3 then [.avx] else [.sse2]
  | .vectors => if t.v3 then [.avx, .avx2] else [.sse2]
  | .floor => if t.v3 then [.sse41] else [.sse2]
  | .countZeros => if t.v3 then [.bmi] else [.sse2]
  | .bitScan => if t.v3 then [.popcnt, .bmi] else [.sse2]

theorem level_sound (t : Target) (s : Site) : (needs t s).all (has t) = true := by
  obtain ⟨w, v⟩ := t
  cases v <;> cases s <;> rfl

/-- What the code was before: vectors by the system, the others for every target. -/
def needsBefore (t : Target) : Site → List Feature
  | .operation => [.avx, .fma]
  | .vectors => if t.windows then [.avx2, .fma] else [.sse2]
  | .floor => [.sse41]
  | .countZeros => if t.v3 then [.bmi] else [.sse2]
  | .bitScan => [.popcnt, .bmi]

theorem level_by_system_unsound :
    (needsBefore ⟨true, false⟩ .vectors).all (has ⟨true, false⟩) = false ∧
    (needsBefore ⟨false, false⟩ .operation).all (has ⟨false, false⟩) = false := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``tenth_is_nearest,
    ``fused_unsound,
    ``lanes_sound,
    ``scalar_add,
    ``wide_sound,
    ``wide_fused_unsound,
    ``order_sound,
    ``one_order_unsound,
    ``order_needs_two_nans,
    ``floor_sound,
    ``trunc_unsound,
    ``level_sound,
    ``level_by_system_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.FloatRound: audited {thms.length} theorems"

run_cmd auditAll

end Fire.FloatRound
