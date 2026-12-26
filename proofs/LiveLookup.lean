import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveLookup

-- The host reads the current token spans and the same arena links as the
-- checker. The model assumes faithful decoding of spans and links. Neither
-- hash equality nor a matching first byte is sufficient for a name match.
abbrev Text := List UInt8

def fastEqual (x y : Text) : Bool :=
  if x.head? = y.head? then x == y else false

theorem literal_sound (x y : Text) : fastEqual x y = (x == y) := by
  unfold fastEqual
  split
  · rfl
  · rename_i h
    have different : x ≠ y := fun same => h (congrArg List.head? same)
    simp [different]

-- The returned zero-based position is used for both linear and bit-flag
-- tables. An absent entry occupies a position, but cannot produce a hit.
def firstSlot (pred : Text → Bool) : List (Option Text) → Option Nat
  | [] => none
  | none :: tail => (firstSlot pred tail).map Nat.succ
  | some key :: tail =>
    if pred key then some 0 else (firstSlot pred tail).map Nat.succ

theorem slots_sound (x : Text) (slots : List (Option Text)) :
    firstSlot (fastEqual x) slots = firstSlot (fun y => x == y) slots := by
  rw [show fastEqual x = (fun y => x == y) from funext (literal_sound x)]

def step (acc : Nat) (b : UInt8) : Nat := (acc * 31 + b.toNat) % 509

def bucket (acc : Nat) : Text → Nat
  | [] => acc
  | c :: rest => bucket (step acc c) rest

theorem hash_sound (acc : Nat) (text : Text) :
    text.foldl step acc = bucket acc text := by
  induction text generalizing acc with
  | nil => rfl
  | cons b bs ih => exact ih (step acc b)

-- The search observes the visible scope in innermost-first order, stopping
-- before the excluded binding if there is one. Empty spellings compare by
-- token identity. A matching name returns that actual binding, not a hash.
structure Token where
  id : Nat
  spelling : Text
  deriving DecidableEq

def name (a b : Token) : Bool :=
  a.id == b.id || (!a.spelling.isEmpty && a.spelling == b.spelling)

def scan (t : Token) : List Token → Option Token
  | [] => none
  | b :: rest =>
    if t.id == b.id then some b
    else if !t.spelling.isEmpty && fastEqual t.spelling b.spelling then some b
    else scan t rest

theorem scope_sound (t : Token) (visible : List Token) :
    scan t visible = visible.find? (name t) := by
  induction visible with
  | nil => rfl
  | cons b rest ih =>
    simp only [scan, List.find?_cons, name, literal_sound, ih]
    cases t.id == b.id <;> cases (!t.spelling.isEmpty && t.spelling == b.spelling) <;> rfl

theorem collision_counterexample :
    bucket 0 [113, 97, 97, 97] = bucket 0 [113, 97, 113, 110] ∧
    fastEqual [113, 97, 97, 97] [113, 97, 113, 110] = false := by decide

theorem identity_counterexample :
    scan ⟨1, []⟩ [⟨2, []⟩] = none ∧
    scan ⟨1, []⟩ [⟨1, []⟩] = some ⟨1, []⟩ := by decide

theorem shadow_counterexample :
    scan ⟨0, [97]⟩ [⟨1, [97]⟩, ⟨2, [97]⟩] ≠
      scan ⟨0, [97]⟩ [⟨2, [97]⟩, ⟨1, [97]⟩] := by decide

run_cmd do
  for name in [``literal_sound, ``slots_sound, ``hash_sound, ``scope_sound,
               ``collision_counterexample, ``identity_counterexample, ``shadow_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveLookup
