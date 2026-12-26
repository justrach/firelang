import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveGrowth

-- Development model of growing groups. Each process advances on its own
-- integer misses. A change of declaration, cache hit or BV fallback leaves
-- the cursor alone. The count freezes on entry to the last group.
structure Cursor where
  group : Nat
  count : Nat
  deriving DecidableEq

def width (stride group : Nat) : Nat := stride * 2 ^ ((group - 1) / 32)

def uncapped (stride : Nat) (s : Cursor) : Cursor :=
  if s.group ≠ 0 ∧ s.count < width stride s.group then ⟨s.group, s.count + 1⟩
  else ⟨s.group + 1, 1⟩

def advance (stride : Nat) (s : Cursor) : Cursor :=
  if s.group = 256 then s else uncapped stride s

def after (stride : Nat) : Nat → Cursor
  | 0 => ⟨0, 0⟩
  | n + 1 => advance stride (after stride n)

theorem contiguous (stride : Nat) (s : Cursor) :
    (advance stride s).group = s.group ∨ (advance stride s).group = s.group + 1 := by
  unfold advance uncapped
  split
  · exact Or.inl rfl
  · split
    · exact Or.inl rfl
    · exact Or.inr rfl

theorem monotone (stride : Nat) (s : Cursor) :
    s.group ≤ (advance stride s).group := by
  rcases contiguous stride s with h | h <;> omega

theorem saturation (stride : Nat) (s : Cursor) (last : s.group = 256) :
    advance stride s = s := by
  simp [advance, last]

-- The initial cursor is the only one without a positive group and count.
-- Even across a width change the new count starts at one.
def InRange (stride : Nat) (s : Cursor) : Prop :=
  1 ≤ s.group ∧ s.group ≤ 256 ∧ 1 ≤ s.count ∧ s.count ≤ width stride s.group

theorem bounded {stride : Nat} (positive : 0 < stride) (n : Nat) :
    InRange stride (after stride (n + 1)) := by
  induction n with
  | zero =>
    have one : 0 < width stride 1 := Nat.mul_pos positive (Nat.pow_pos (by decide))
    change InRange stride ⟨1, 1⟩
    exact ⟨by decide, by decide, by decide, one⟩
  | succ n ih =>
    rw [after]
    generalize after stride (n + 1) = s at *
    unfold advance
    split
    · exact ih
    · rename_i more
      unfold uncapped
      split
      · rename_i grow
        exact ⟨ih.1, ih.2.1, Nat.succ_pos _, grow.2⟩
      · have bound := ih.2.1
        exact ⟨Nat.succ_pos _, by dsimp; omega, Nat.le_refl _,
               Nat.mul_pos positive (Nat.pow_pos (by decide))⟩

-- Only the second component is a publishable answer. The first is local
-- traversal state. Verified RAM hits never publish, and essential checks
-- require resolution even when a different worker owns the group.
def walk {α : Type} (s : Cursor) (claim : Nat) (hit essential : Bool)
    (resolve predict : α) : α × Option α :=
  if hit then (resolve, none)
  else if 0 < claim ∧ claim = s.group then (resolve, some resolve)
  else (if essential then resolve else predict, none)

-- No correspondence between different workers' widths, ordinals or claims
-- is assumed. The parent still needs the exact query guard of LiveBatch.
theorem owner_only {α : Type} {s : Cursor} {claim : Nat} {hit essential : Bool}
    {resolve predict answer : α}
    (sent : (walk s claim hit essential resolve predict).2 = some answer) :
    0 < claim ∧ claim = s.group ∧ answer = resolve := by
  unfold walk at sent
  split at sent
  · contradiction
  split at sent
  · rename_i owned
    exact ⟨owned.1, owned.2, (Option.some.inj sent).symm⟩
  · contradiction

theorem nonowner_silent {α : Type} (stride n claim : Nat) (hit essential : Bool)
    (resolve predict : α) (other : claim = 0 ∨ claim ≠ (after stride n).group) :
    (walk (after stride n) claim hit essential resolve predict).2 = none := by
  cases h : (walk (after stride n) claim hit essential resolve predict).2 with
  | none => rfl
  | some answer =>
    have owner := owner_only h
    omega

-- The second miss belongs to different groups at two different widths.
-- The worker whose claim no longer matches may only predict privately.
theorem differing_widths :
    walk (after 1 2) 1 false false false true = (true, none) ∧
    walk (after 2 2) 1 false false false true = (false, some false) := by decide

-- Start at the first miss in group 256. Without saturation another 128
-- misses at unit stride carry us outside the pipe range.
set_option maxRecDepth 4096 in
theorem uncapped_overflow :
    let s : Cursor := ⟨256, 1⟩
    (Nat.repeat (uncapped 1) 128 s).group = 257 ∧
    Nat.repeat (advance 1) 128 s = s := by decide

run_cmd do
  for name in [``contiguous, ``monotone, ``saturation, ``bounded,
               ``owner_only, ``nonowner_silent, ``differing_widths, ``uncapped_overflow] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveGrowth
