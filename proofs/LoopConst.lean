import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness of constants on ARM64: `maskImm` and `imm` in bootstrap/arm.fire, and
-- the constants of a loop that wait in registers, `lKq` to `lKz` and `loopTrimHoist` in
-- bootstrap/loop.fire.
--
-- The invariants:
--   1. A field that `maskImm` returns stands for exactly the given word. AND, ORR and EOR read
--      it as N, immr and imms: an element of s bits that repeats, with bit i set if
--      (i + immr) mod s is below the number of ones.
--   2. A word with two equal halves is its lower half, combined with itself 32 places higher.
--   3. A loop reads a constant from a register that holds it before the first round. The
--      registers of constants lie above all others that the loop writes, and among those that a
--      callee preserves. The trial finds the highest register the loop needs; the second pass
--      counts only if it needs no higher one.
--   4. A bound, a slice's length less a literal, waits in a register in the same way (`lKl`), if
--      the length does: no round changes that slice, so the bound is the same in every round. The
--      subtraction before the loop wraps when the length is smaller; then no round reads it.
-- x86-64 has instructions with a 64-bit constant and does none of this.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopConst

-- 1. `maskSize`: the smallest element. An element of level n has 2^(n+1) bits.
def element : Nat → Nat → Nat × Nat
  | 0, a => (0, a)
  | n + 1, a =>
    if a % 2 ^ 2 ^ (n + 1) = a / 2 ^ 2 ^ (n + 1) then element n (a % 2 ^ 2 ^ (n + 1)) else (n + 1, a)

theorem sub_mod (d p i : Nat) (h : d ∣ p) (hi : p ≤ i) : (i - p) % d = i % d := by
  obtain ⟨c, rfl⟩ := h
  have : i = (i - d * c) + d * c := by omega
  conv => rhs; rw [this, Nat.add_mul_mod_self_left]

theorem element_sound (n a : Nat) (h : a < 2 ^ 2 ^ (n + 1)) :
    (element n a).1 ≤ n ∧ (element n a).2 < 2 ^ 2 ^ ((element n a).1 + 1) ∧
    ∀ i, i < 2 ^ (n + 1) → a.testBit i = (element n a).2.testBit (i % 2 ^ ((element n a).1 + 1)) := by
  induction n generalizing a with
  | zero => exact ⟨Nat.le_refl _, h, fun i hi => by simp only [element]; rw [Nat.mod_eq_of_lt hi]⟩
  | succ n ih =>
    by_cases e : a % 2 ^ 2 ^ (n + 1) = a / 2 ^ 2 ^ (n + 1)
    · have lt : a % 2 ^ 2 ^ (n + 1) < 2 ^ 2 ^ (n + 1) := Nat.mod_lt _ (Nat.two_pow_pos _)
      obtain ⟨le, small, bits⟩ := ih _ lt
      simp only [element, e, ite_true]
      rw [e] at le small bits
      refine ⟨Nat.le_succ_of_le le, small, fun i hi => ?_⟩
      have double : 2 ^ (n + 1 + 1) = 2 ^ (n + 1) + 2 ^ (n + 1) := by rw [Nat.pow_succ]; omega
      by_cases low : i < 2 ^ (n + 1)
      · rw [← bits i low, ← e, Nat.testBit_mod_two_pow]; simp [low]
      · have hj : i - 2 ^ (n + 1) < 2 ^ (n + 1) := by omega
        have : a.testBit i = (a / 2 ^ 2 ^ (n + 1)).testBit (i - 2 ^ (n + 1)) := by
          rw [Nat.testBit_div_two_pow]; congr 1; omega
        rw [this, bits _ hj]
        congr 1
        exact sub_mod _ _ i (Nat.pow_dvd_pow 2 (Nat.succ_le_succ le)) (by omega)
    · simp only [element, e, ite_false]
      exact ⟨Nat.le_refl _, h, fun i hi => by rw [Nat.mod_eq_of_lt hi]⟩

-- `maskRun`: turn the element right, one place after the other, until only its lowest k bits are set.
def turn (s a : Nat) : Nat := a / 2 + 2 ^ (s - 1) * (a % 2)

def turns (s : Nat) : Nat → Nat → Nat
  | 0, a => a
  | r + 1, a => turn s (turns s r a)

theorem turn_lt (s a : Nat) (hs : 0 < s) (h : a < 2 ^ s) : turn s a < 2 ^ s := by
  have : 2 ^ s = 2 * 2 ^ (s - 1) := by rw [← Nat.pow_succ']; congr 1; omega
  unfold turn
  rcases Nat.mod_two_eq_zero_or_one a with e | e <;> rw [e] <;> omega

theorem turn_bit (s a i : Nat) (h : a < 2 ^ s) (hi : i < s) : (turn s a).testBit i = a.testBit ((i + 1) % s) := by
  have p : 2 ^ s = 2 * 2 ^ (s - 1) := by rw [← Nat.pow_succ']; congr 1; omega
  have low : a / 2 < 2 ^ (s - 1) := by omega
  unfold turn
  rw [Nat.add_comm, Nat.testBit_two_pow_mul_add _ low]
  by_cases last : i < s - 1
  · rw [ite_eq_left last, Nat.mod_eq_of_lt (by omega), Nat.testBit_succ]
  · have : i = s - 1 := by omega
    subst this
    rw [ite_eq_right (by omega), show s - 1 + 1 = s by omega, Nat.mod_self, Nat.sub_self]
    simp [Nat.testBit_zero]

theorem turns_bit (s r a : Nat) (h : a < 2 ^ s) (hs : 0 < s) :
    turns s r a < 2 ^ s ∧ ∀ i, i < s → (turns s r a).testBit i = a.testBit ((i + r) % s) := by
  induction r with
  | zero => exact ⟨h, fun i hi => by simp [turns, Nat.mod_eq_of_lt hi]⟩
  | succ r ih =>
    refine ⟨turn_lt _ _ hs ih.1, fun i hi => ?_⟩
    simp only [turns]
    rw [turn_bit _ _ _ ih.1 hi, ih.2 _ (Nat.mod_lt _ hs), Nat.mod_add_mod]
    congr 2; omega

-- After r turns k ones are left, and immr is (s - r) mod s.
theorem run_sound (s k r a : Nat) (h : a < 2 ^ s) (hr : r < s) (ones : turns s r a = 2 ^ k - 1) :
    ∀ i, i < s → a.testBit i = decide ((i + (s - r) % s) % s < k) := by
  intro i hi
  have hs : 0 < s := by omega
  have b := (turns_bit s r a h hs).2 ((i + (s - r) % s) % s) (Nat.mod_lt _ hs)
  rw [ones, Nat.testBit_two_pow_sub_one, Nat.mod_add_mod] at b
  rw [b]; congr 1
  by_cases z : r = 0
  · subst z; simp [Nat.mod_eq_of_lt hi]
  · rw [Nat.mod_eq_of_lt (show s - r < s by omega), show i + (s - r) + r = i + s by omega, Nat.add_mod_right, Nat.mod_eq_of_lt hi]

-- The field in the instruction, in units of 1024, and how the processor reads it.
def field (s k immr : Nat) : Nat := (if s = 64 then 4096 else 64 - s * 2) + immr * 64 + k - 1

structure Reads (f s k immr : Nat) : Prop where
  size : ∃ len, len ≤ 6 ∧ s = 2 ^ len ∧ 2 ^ len ≤ f / 4096 * 64 + (63 - f % 64) ∧ f / 4096 * 64 + (63 - f % 64) < 2 ^ (len + 1)
  ones : f % 64 % s + 1 = k
  rotation : f / 64 % 64 % s = immr

theorem field_sound (len k immr : Nat) (h1 : 1 ≤ len) (h6 : len ≤ 6) (hk : 0 < k) (ks : k < 2 ^ len) (hr : immr < 2 ^ len) :
    Reads (field (2 ^ len) k immr) (2 ^ len) k immr := by
  have : len = 1 ∨ len = 2 ∨ len = 3 ∨ len = 4 ∨ len = 5 ∨ len = 6 := by omega
  rcases this with rfl | rfl | rfl | rfl | rfl | rfl <;>
    simp only [Nat.reducePow, field, Nat.reduceEqDiff, ite_false, ite_true] at * <;>
    exact ⟨⟨_, h6, by simp, by simp only [Nat.reducePow]; omega, by simp only [Nat.reduceAdd, Nat.reducePow]; omega⟩, by omega, by omega⟩

-- `maskImm`: if the element of a has a run of k ones after r turns, the field stands for a.
theorem mask_sound (a k r : Nat) (h : a < 2 ^ 64) :
    let n := (element 5 a).1
    let s := 2 ^ (n + 1)
    r < s → 0 < k → k < s → turns s r (element 5 a).2 = 2 ^ k - 1 →
    Reads (field s k ((s - r) % s)) s k ((s - r) % s) ∧
    ∀ i, i < 64 → a.testBit i = decide ((i + (s - r) % s) % s < k) := by
  intro n s hr hk ks ones
  obtain ⟨le, small, bits⟩ := element_sound 5 a h
  have hs : 0 < s := Nat.two_pow_pos _
  refine ⟨field_sound (n + 1) k _ (by omega) (by omega) hk ks (Nat.mod_lt _ hs), fun i hi => ?_⟩
  rw [bits i hi, run_sound s k r _ small hr ones _ (Nat.mod_lt _ hs), Nat.mod_add_mod]

-- 2. MOV, MOVK and ORR with a shifted register.
theorem halves_sound (a : Nat) (h : a % 2 ^ 32 = a / 2 ^ 32) :
    (a % 2 ^ 32) ||| (2 ^ 32 * (a % 2 ^ 32)) = a := by
  rw [Nat.or_comm, ← Nat.two_pow_add_eq_or_of_lt (Nat.mod_lt _ (by decide))]
  omega

-- 3. A loop: instructions that read a constant or a bound, and calls.
abbrev File := Nat → Nat

def set (m : File) (i v : Nat) : File := fun j => if j = i then v else m j

-- What can wait in a register: a word, or the length in register h less k, modulo 2^64 as SUB computes it.
inductive Key where
  | word (c : Nat)
  | bound (h k : Nat)
  deriving DecidableEq

def val (m : File) : Key → Nat
  | .word c => c
  | .bound h k => (m h + (2 ^ 64 - k)) % 2 ^ 64

inductive Ins where
  | op (dst : Nat) (c : Key) (f : File → Nat → Nat)
  | call (out : File → File)

-- `at_ c` is the register of c, if it has one.
def step (at_ : Key → Option Nat) (m : File) : Ins → File
  | .op d c f => set m d (f m (match at_ c with | some r => m r | none => val m c))
  | .call out => fun x => if 19 ≤ x ∧ x ≤ 28 then m x else out m x

def rounds (at_ : Key → Option Nat) (body : List Ins) : Nat → File → File
  | 0, m => m
  | n + 1, m => rounds at_ body n (body.foldl (step at_) m)

def Loaded (at_ : Key → Option Nat) (m : File) : Prop := ∀ c r, at_ c = some r → m r = val m c

-- The registers of words and bounds, and those of the lengths (`loopHoistLen`), which no instruction of the loop writes.
def Placed (at_ : Key → Option Nat) (high : Nat) : Prop := ∀ c r, at_ c = some r → high < r ∧ 19 ≤ r ∧ r ≤ 28

def Below (at_ : Key → Option Nat) (high : Nat) : Ins → Prop
  | .op d _ _ => d ≤ high ∧ ∀ h k r, at_ (.bound h k) = some r → d ≠ h
  | .call _ => ∀ h k r, at_ (.bound h k) = some r → 19 ≤ h ∧ h ≤ 28

theorem step_sound (at_ : Key → Option Nat) (high : Nat) (m : File) (i : Ins)
    (place : Placed at_ high) (below : Below at_ high i) (loaded : Loaded at_ m) :
    step at_ m i = step (fun _ => none) m i ∧ Loaded at_ (step at_ m i) := by
  cases i with
  | op d c f =>
    refine ⟨?_, fun c' r hr => ?_⟩
    · simp only [step]; cases h : at_ c with
      | none => rfl
      | some r => simp only [loaded c r h]
    · have := place c' r hr
      have low := below.1
      have same : val (step at_ m (.op d c f)) c' = val m c' := by
        cases c' with
        | word c' => rfl
        | bound h k => simp only [val, step, set]; rw [ite_eq_right (below.2 h k r hr).symm]
      rw [same]; simp only [step, set]; rw [ite_eq_right (by omega)]; exact loaded c' r hr
  | call out =>
    refine ⟨rfl, fun c r hr => ?_⟩
    have := place c r hr
    have same : val (step at_ m (.call out)) c = val m c := by
      cases c with
      | word c => rfl
      | bound h k => simp only [val, step]; rw [ite_eq_left (below h k r hr)]
    rw [same]; simp only [step]; rw [ite_eq_left ⟨this.2.1, this.2.2⟩]; exact loaded c r hr

theorem body_sound (at_ : Key → Option Nat) (high : Nat) (body : List Ins) (m : File)
    (place : Placed at_ high) (below : ∀ i ∈ body, Below at_ high i) (loaded : Loaded at_ m) :
    body.foldl (step at_) m = body.foldl (step (fun _ => none)) m ∧ Loaded at_ (body.foldl (step at_) m) := by
  induction body generalizing m with
  | nil => exact ⟨rfl, loaded⟩
  | cons i body ih =>
    obtain ⟨e, l⟩ := step_sound at_ high m i place (below i (by simp)) loaded
    simp only [List.foldl_cons]
    obtain ⟨e', l'⟩ := ih (step at_ m i) (fun j hj => below j (by simp [hj])) l
    exact ⟨by rw [e', e], l'⟩

-- Any number of rounds computes the same as with the constants and subtractions in the instructions.
theorem hoist_sound (at_ : Key → Option Nat) (high : Nat) (body : List Ins) (n : Nat) (m : File)
    (place : Placed at_ high) (below : ∀ i ∈ body, Below at_ high i) (loaded : Loaded at_ m) :
    rounds at_ body n m = rounds (fun _ => none) body n m := by
  induction n generalizing m with
  | zero => rfl
  | succ n ih =>
    obtain ⟨e, l⟩ := body_sound at_ high body m place below loaded
    simp only [rounds]; rw [ih _ l, e]

-- `lKz`: MOV of k and SUB before the loop load a bound, also when the length is below k and no round may use it.
theorem bound_loaded (m : File) (h k r : Nat) (hk : k ≤ 2 ^ 64) (away : r ≠ h) :
    let m' := set m r ((m h + (2 ^ 64 - k)) % 2 ^ 64)
    m' r = val m' (.bound h k) ∧ (k ≤ m h → m h < 2 ^ 64 → m' r = m h - k) := by
  simp only [val, set]
  simp only [ite_true, ite_eq_right away.symm]
  exact ⟨trivial, fun le lt => by omega⟩

-- 2 is 1 after one turn, but as immr one turn stands for the word with only bit 63.
theorem rotation_direction_counterexample :
    ∃ a s k r : Nat, turns s r a = 2 ^ k - 1 ∧ a.testBit 63 ≠ decide ((63 + r % s) % s < k) :=
  ⟨2, 64, 1, 1, by decide⟩

-- The two halves of 0x100000002 differ.
theorem halves_counterexample :
    ∃ a : Nat, a % 2 ^ 32 ≠ a / 2 ^ 32 ∧ (a % 2 ^ 32) ||| (2 ^ 32 * (a % 2 ^ 32)) ≠ a :=
  ⟨0x100000002, by decide⟩

-- The loop needs one register more than the trial said, and it is the one of the constant.
theorem high_register_counterexample :
    ∃ (body : List Ins) (m : File), let at_ : Key → Option Nat := fun c => if c = .word 7 then some 20 else none
      Loaded at_ m ∧ rounds at_ body 2 m 8 ≠ rounds (fun _ => none) body 2 m 8 :=
  ⟨[.op 8 (.word 7) (fun _ c => c), .op 20 (.word 1) (fun _ c => c)], fun _ => 7,
    fun c r h => by simp only [Option.ite_none_right_eq_some] at h; rw [h.1]; rfl, by decide⟩

-- A constant in x8 does not survive a call.
theorem caller_saved_counterexample :
    ∃ (body : List Ins) (m : File), let at_ : Key → Option Nat := fun c => if c = .word 7 then some 8 else none
      Loaded at_ m ∧ rounds at_ body 1 m 0 ≠ rounds (fun _ => none) body 1 m 0 :=
  ⟨[.call (fun _ _ => 5), .op 0 (.word 7) (fun _ c => c)], fun _ => 7,
    fun c r h => by simp only [Option.ite_none_right_eq_some] at h; rw [h.1]; rfl, by decide⟩

-- The loop goes on with another slice, so its length changes and the bound does not. `lPk` keeps such a length out of
-- the registers, and `lKl` takes only lengths that are in one.
theorem moving_length_counterexample :
    ∃ (body : List Ins) (m : File), let at_ : Key → Option Nat := fun c => if c = .bound 19 8 then some 20 else none
      Loaded at_ m ∧ rounds at_ body 2 m 0 ≠ rounds (fun _ => none) body 2 m 0 :=
  ⟨[.op 0 (.bound 19 8) (fun _ c => c), .op 19 (.word 64) (fun _ c => c)], fun r => if r = 20 then 92 else 100,
    fun c r h => by simp only [Option.ite_none_right_eq_some] at h; obtain ⟨rfl, h⟩ := h; cases h; decide, by decide⟩

-- Two slices with bounds of the same k need two registers: the pool looks for the length as well as for k.
theorem other_length_counterexample : ∃ m : File, val m (.bound 19 8) ≠ val m (.bound 21 8) :=
  ⟨fun r => r + 8, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``element_sound, ``turn_lt, ``turn_bit, ``turns_bit, ``run_sound, ``field_sound, ``mask_sound, ``halves_sound,
    ``step_sound, ``body_sound, ``hoist_sound, ``bound_loaded, ``rotation_direction_counterexample, ``halves_counterexample,
    ``high_register_counterexample, ``caller_saved_counterexample, ``moving_length_counterexample, ``other_length_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopConst: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopConst
