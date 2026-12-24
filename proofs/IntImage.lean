import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model of bootstrap/proofint.fire. A word query is rewritten over Int, and
-- only an unsatisfiable image is trusted. That is sound when every word model
-- has an integer image that satisfies the rewritten query.
set_option autoImplicit false
set_option warningAsError true
namespace Fire.IntImage

abbrev Word := BitVec 64
abbrev M : Int := 18446744073709551616

def rng (x : Int) : Prop := 0 ≤ x ∧ x < M
instance (x : Int) : Decidable (rng x) := inferInstanceAs (Decidable (_ ∧ _))
def rv (x : Int) : Int := x % M
def img (w : Word) : Int := (w.toNat : Int)

-- The definitions emitted by ivPrelude, in the same order.
def ivadd (a b : Int) : Int := (a + b) - (if a + b < M then 0 else M)
def ivsub (a b : Int) : Int := (a - b) + (if b ≤ a then 0 else M)
def ivmul (a b : Int) : Int := let p := a * b; if p < M then p else p % M
def ivudiv (a b : Int) : Int := if b = 0 then M - 1 else a / b
def ivurem (a b : Int) : Int := if b = 0 then a else a % b
def ivule (a b : Int) : Prop := 0 ≤ a ∧ a ≤ b
def ivult (a b : Int) : Prop := 0 ≤ a ∧ a < b
def mulok (a b : Int) : Prop := a * b < M
def p1 (k b v : Int) : Int := if 1 = (k / b) % 2 then v else 1
def p2 (k : Int) : Int := p1 k 1 2 * p1 k 2 4 * p1 k 4 16 * p1 k 8 256 * p1 k 16 65536 * p1 k 32 4294967296
def ivshl (a b : Int) : Int := if b < 64 then ivmul a (p2 b) else 0
def ivlshr (a b : Int) : Int := if b < 64 then a / p2 b else 0

theorem img_rng (w : Word) : rng (img w) := by
  have := w.isLt; unfold rng img M; omega

theorem rv_img (w : Word) : rv (img w) = img w := by
  have := w.isLt; unfold rv img M; omega

theorem add_img (a b : Word) : ivadd (img a) (img b) = img (a + b) := by
  have ha := a.isLt; have hb := b.isLt
  simp only [ivadd, img, M, BitVec.toNat_add]; omega

theorem sub_img (a b : Word) : ivsub (img a) (img b) = img (a - b) := by
  have ha := a.isLt; have hb := b.isLt
  simp only [ivsub, img, M, BitVec.toNat_sub]; omega

theorem mul_img (a b : Word) : ivmul (img a) (img b) = img (a * b) := by
  have cast : (a.toNat : Int) * b.toNat = ((a.toNat * b.toNat : Nat) : Int) := by simp
  simp only [ivmul, img, M, BitVec.toNat_mul, cast]
  generalize a.toNat * b.toNat = p
  omega

theorem udiv_img (a b : Word) (h : b ≠ 0#64) : ivudiv (img a) (img b) = img (a / b) := by
  have hb : b.toNat ≠ 0 := fun e => h (BitVec.eq_of_toNat_eq (by simpa using e))
  simp [ivudiv, img, hb]

theorem urem_img (a b : Word) : ivurem (img a) (img b) = img (a % b) := by
  simp only [ivurem, img, BitVec.toNat_umod]
  by_cases h : b.toNat = 0
  · simp [h]
  · simp [h]

theorem p2_pow : ∀ k : Fin 64, p2 (k.val : Int) = ((2 ^ k.val : Nat) : Int) := by decide

theorem lshr_img (a b : Word) : ivlshr (img a) (img b) = img (a >>> b) := by
  simp only [ivlshr, img, BitVec.ushiftRight_eq', BitVec.toNat_ushiftRight, Nat.shiftRight_eq_div_pow]
  by_cases hk : b.toNat < 64
  · have hz : (b.toNat : Int) < 64 := by omega
    rw [p2_pow ⟨b.toNat, hk⟩]; simp [hz]
  · have hz : ¬ (b.toNat : Int) < 64 := by omega
    have hk : 64 ≤ b.toNat := by omega
    have := Nat.pow_le_pow_right (n := 2) (by decide) hk
    have ha := a.isLt
    rw [Nat.div_eq_of_lt (by omega)]; simp [hz]

theorem shl_img (a b : Word) : ivshl (img a) (img b) = img (a <<< b) := by
  simp only [ivshl, img, BitVec.shiftLeft_eq', BitVec.toNat_shiftLeft, Nat.shiftLeft_eq]
  by_cases hk : b.toNat < 64
  · have hz : (b.toNat : Int) < 64 := by omega
    rw [p2_pow ⟨b.toNat, hk⟩]
    have cast : (a.toNat : Int) * ((2 ^ b.toNat : Nat) : Int) = ((a.toNat * 2 ^ b.toNat : Nat) : Int) := by simp
    simp only [ivmul, M, cast, hz]
    generalize a.toNat * 2 ^ b.toNat = p
    simp only [ite_true]; omega
  · have hz : ¬ (b.toNat : Int) < 64 := by omega
    have hk : 64 ≤ b.toNat := by omega
    have : 2 ^ 64 ∣ a.toNat * 2 ^ b.toNat := Nat.dvd_trans (Nat.pow_dvd_pow 2 hk) (Nat.dvd_mul_left _ _)
    rw [Nat.mod_eq_zero_of_dvd this]; simp [hz]

theorem and_low (a : Word) (k : Nat) : ((a.toNat &&& (2 ^ k - 1) : Nat) : Int) = img a % ((2 ^ k : Nat) : Int) := by
  rw [Nat.and_two_pow_sub_one_eq_mod, img, Int.natCast_emod]

-- Fire's multiply obligation reads the high half of a 128-bit product.
theorem mulok_img (a b : Word) : mulok (img a) (img b) ↔ a.toNat * b.toNat < 2 ^ 64 := by
  have cast : (a.toNat : Int) * b.toNat = ((a.toNat * b.toNat : Nat) : Int) := by simp
  simp only [mulok, img, M, cast]; omega

-- Opaque functions stand for masks, xor, extracts, reads and lengths. Any
-- word interpretation extends to Int; the wrapper pins in-range results.
inductive Term where
  | var (n : Nat) | lit (w : Word)
  | add (a b : Term) | sub (a b : Term) | mul (a b : Term)
  | udiv (a b : Term) | urem (a b : Term) | shl (a b : Term) | lshr (a b : Term)
  | app (f : Nat) (a b : Term)

inductive Form where
  | eq (a b : Term) | ule (a b : Term) | ult (a b : Term) | mulok (a b : Term)
  | not (p : Form) | and (p q : Form) | or (p q : Form)
  | all (n : Term) (p : Form) -- forall i, i < n -> p

abbrev Fn (α : Type) := Nat → α → α → α
def push {α : Type} (x : α) (r : Nat → α) : Nat → α | 0 => x | n + 1 => r n

-- SMT-LIB bvudiv returns all ones for a zero divisor.
def wdiv (a b : Word) : Word := if b = 0#64 then BitVec.allOnes 64 else a / b

def Term.word (F : Fn Word) (r : Nat → Word) : Term → Word
  | var n => r n | lit w => w
  | add a b => a.word F r + b.word F r | sub a b => a.word F r - b.word F r
  | mul a b => a.word F r * b.word F r | udiv a b => wdiv (a.word F r) (b.word F r)
  | urem a b => a.word F r % b.word F r
  | shl a b => a.word F r <<< b.word F r | lshr a b => a.word F r >>> b.word F r
  | app f a b => F f (a.word F r) (b.word F r)

def Term.int (F : Fn Int) (r : Nat → Int) : Term → Int
  | var n => r n | lit w => img w
  | add a b => ivadd (a.int F r) (b.int F r) | sub a b => ivsub (a.int F r) (b.int F r)
  | mul a b => ivmul (a.int F r) (b.int F r) | udiv a b => ivudiv (a.int F r) (b.int F r)
  | urem a b => ivurem (a.int F r) (b.int F r)
  | shl a b => ivshl (a.int F r) (b.int F r) | lshr a b => ivlshr (a.int F r) (b.int F r)
  | app f a b => rv (F f (a.int F r) (b.int F r))

def Form.word (F : Fn Word) : (Nat → Word) → Form → Prop
  | r, eq a b => a.word F r = b.word F r
  | r, ule a b => a.word F r ≤ b.word F r
  | r, ult a b => a.word F r < b.word F r
  | r, mulok a b => (a.word F r).toNat * (b.word F r).toNat < 2 ^ 64
  | r, not p => ¬ p.word F r | r, and p q => p.word F r ∧ q.word F r | r, or p q => p.word F r ∨ q.word F r
  | r, all n p => ∀ i : Word, i < n.word F r → p.word F (push i r)

def Form.int (F : Fn Int) : (Nat → Int) → Form → Prop
  | r, eq a b => a.int F r = b.int F r
  | r, ule a b => ivule (a.int F r) (b.int F r)
  | r, ult a b => ivult (a.int F r) (b.int F r)
  | r, mulok a b => IntImage.mulok (a.int F r) (b.int F r)
  | r, not p => ¬ p.int F r | r, and p q => p.int F r ∧ q.int F r | r, or p q => p.int F r ∨ q.int F r
  | r, all n p => ∀ i : Int, ivult i (n.int F r) → p.int F (push i r)

def lift (F : Fn Word) : Fn Int := fun f a b => img (F f (BitVec.ofInt 64 a) (BitVec.ofInt 64 b))

theorem ofInt_img (w : Word) : BitVec.ofInt 64 (img w) = w := by simp [img]

theorem img_ofInt (i : Int) (h : rng i) : img (BitVec.ofInt 64 i) = i := by
  unfold rng M at h; simp only [img, BitVec.toNat_ofInt]; omega

theorem img_inj {a b : Word} : img a = img b ↔ a = b :=
  ⟨fun h => BitVec.eq_of_toNat_eq (by unfold img at h; omega), fun h => h ▸ rfl⟩

theorem term_img (F : Fn Word) (r : Nat → Word) (t : Term) :
    t.int (lift F) (fun n => img (r n)) = img (t.word F r) := by
  induction t with
  | var n => rfl
  | lit w => rfl
  | add a b ha hb => simp only [Term.int, Term.word, ha, hb, add_img]
  | sub a b ha hb => simp only [Term.int, Term.word, ha, hb, sub_img]
  | mul a b ha hb => simp only [Term.int, Term.word, ha, hb, mul_img]
  | udiv a b ha hb =>
    simp only [Term.int, Term.word, ha, hb, wdiv]
    split
    · rename_i h; rw [h]; rfl
    · rename_i h; exact udiv_img _ _ h
  | urem a b ha hb => simp only [Term.int, Term.word, ha, hb, urem_img]
  | shl a b ha hb => simp only [Term.int, Term.word, ha, hb, shl_img]
  | lshr a b ha hb => simp only [Term.int, Term.word, ha, hb, lshr_img]
  | app f a b ha hb => simp only [Term.int, Term.word, ha, hb, lift, ofInt_img, rv_img]

theorem push_img (i : Word) (r : Nat → Word) :
    push (img i) (fun n => img (r n)) = fun n => img (push i r n) := by
  funext n; cases n <;> rfl

theorem form_img (F : Fn Word) (p : Form) :
    ∀ r : Nat → Word, p.int (lift F) (fun n => img (r n)) ↔ p.word F r := by
  induction p with
  | eq a b => intro r; simp only [Form.int, Form.word, term_img, img_inj]
  | ule a b => intro r; simp only [Form.int, Form.word, term_img, ivule, BitVec.le_def]; unfold img; omega
  | ult a b => intro r; simp only [Form.int, Form.word, term_img, ivult, BitVec.lt_def]; unfold img; omega
  | mulok a b => intro r; simp only [Form.int, Form.word, term_img, mulok_img]
  | not p h => intro r; simp only [Form.int, Form.word, h]
  | and p q hp hq => intro r; simp only [Form.int, Form.word, hp, hq]
  | or p q hp hq => intro r; simp only [Form.int, Form.word, hp, hq]
  | all n p h =>
    intro r; simp only [Form.int, Form.word, term_img]
    constructor
    · intro all i lt
      have := all (img i) (by rw [BitVec.lt_def] at lt; unfold ivult img; omega)
      rwa [push_img, h] at this
    · intro all i lt
      have hi : rng i := by have := img_rng (n.word F r); unfold ivult at lt; unfold rng at *; omega
      have := all (BitVec.ofInt 64 i) (by
        have e := img_ofInt i hi; unfold ivult img at lt; unfold img at e; rw [BitVec.lt_def]; omega)
      rw [← h, ← push_img, img_ofInt i hi] at this; exact this

-- Integer constants are asserted in range. No integer model means no word
-- model, so an obligation refuted over Int is refuted over words.
theorem unsat_transfers (p : Form)
    (unsat : ¬ ∃ F r, (∀ n, rng (r n)) ∧ p.int F r) : ¬ ∃ F r, p.word F r := by
  intro ⟨F, r, h⟩
  exact unsat ⟨lift F, fun n => img (r n), fun n => img_rng (r n), (form_img F p r).mpr h⟩

-- The converse direction fails: a satisfiable image proves nothing, because
-- opaque integer functions forget their word meaning. x & x = x is an example.
theorem sat_does_not_transfer :
    (∃ F : Int → Int → Int, rv (F 1 1) ≠ 1) ∧ ∀ x : Word, x &&& x = x :=
  ⟨⟨fun _ _ => 0, by decide⟩, fun x => BitVec.and_self⟩

-- Reading the overflow test through the wrapped product accepts everything.
theorem wrapped_mulok_unsound :
    (∀ a b : Word, img (a * b) < M) ∧ ¬ ∀ a b : Word, a.toNat * b.toNat < 2 ^ 64 :=
  ⟨fun a b => (img_rng (a * b)).2, fun h => absurd (h (BitVec.ofNat 64 (2 ^ 32)) (BitVec.ofNat 64 (2 ^ 32))) (by decide)⟩

-- An unguarded word binder is true for every word and false over Int, so a
-- hypothesis of this shape would make the image unsatisfiable for free. The
-- lower bound in ivult is what excludes negative binders.
theorem unguarded_binder_unsound :
    (∀ i : Word, i.toNat ≤ 2 ^ 64 - 1) ∧ ¬ ∀ i : Int, i ≤ M - 1 :=
  ⟨fun i => by have := i.isLt; omega, fun h => absurd (h M) (by decide)⟩

theorem unsigned_guard_needed :
    (∀ i n : Word, i < n → 0 ≤ img i) ∧ ¬ ∀ i n : Int, i < n → 0 ≤ i :=
  ⟨fun i _ _ => (img_rng i).1, fun h => absurd (h (-1) 0 (by decide)) (by decide)⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``term_img,
    ``form_img,
    ``unsat_transfers,
    ``mulok_img,
    ``and_low,
    ``sat_does_not_transfer,
    ``wrapped_mulok_unsound,
    ``unguarded_binder_unsound,
    ``unsigned_guard_needed
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.IntImage: audited {thms.length} theorems"

run_cmd auditAll

end Fire.IntImage
