import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveLexer

-- The scanner preserves the reference lexer's token and highest observed
-- byte, including bytes beyond the token's end. The differential probe
-- checks the actual byte classification and offsets in the two lexers.
structure Token where
  spelling : String
  stop : Nat
  observed : Nat
  op : Nat

structure State where
  offset : Nat
  high : Nat
  op : Nat
  scratch : Nat × Nat × Nat
  names : List String
  deriving DecidableEq

-- The checked prescan erases the token arena after every token and leaves
-- the operator and high-water mark visible. Handle signature discovery
-- and interpolation as arbitrary ordinary effects.
def plain (s : State) (t : Token) : State :=
  { s with offset := t.stop, high := max s.high t.observed,
           op := t.op, scratch := (0, 0, 0) }

def special (t : Token) : Bool :=
  t.spelling == "def" || t.spelling == "fn" || t.spelling == "f"

def scan (handle : State → Token → State) : State → List Token → State
  | s, [] => s
  | s, t :: rest => scan handle (if special t then handle s t else plain s t) rest

-- Batch the consecutive plain tokens up to the next checkpoint. Intermediate
-- operator and scratch writes are dead; only the last ones can be observed.
def batch (bound : Nat) (handle : State → Token → State) : State → List Token → State
  | s, [] => s
  | s, t :: rest =>
    if s.offset ≥ bound ∨ special t then scan handle s (t :: rest)
    else
      let next := { s with offset := t.stop, high := max s.high t.observed }
      match rest with
      | [] => plain s t
      | u :: _ =>
        if next.offset ≥ bound ∨ special u then scan handle (plain s t) rest
        else batch bound handle next rest

theorem batch_sound (bound : Nat) (handle : State → Token → State)
    (s : State) (tokens : List Token) :
    batch bound handle s tokens = scan handle s tokens := by
  induction tokens generalizing s with
  | nil => rfl
  | cons t rest ih =>
    rw [batch]
    split
    · rfl
    · rename_i ok
      have regular : special t = false := by simp_all
      simp only [scan, regular, Bool.false_eq_true, ite_false]
      cases rest with
      | nil => rfl
      | cons u more =>
        dsimp only
        split
        · rfl
        · rename_i ok'
          have regular' : special u = false := by simp_all
          rw [ih]
          simp [scan, regular', plain]

-- Exact string equality implies equal lengths. Grouping the same reserved
-- words by length never changes membership in the current language mode.
theorem length_sound (name : String) (words : List String) :
    name ∈ words.filter (fun w => w.length == name.length) ↔ name ∈ words := by
  simp

def initial : State := ⟨0, 0, 0, (0, 0, 0), []⟩

-- Skipping a signature could lose a visible name. Recording only the span
-- could miss a following byte that extends an identifier on the next edit.
theorem signature_counterexample :
    let t : Token := ⟨"def", 3, 4, 0⟩
    scan (fun s _ => { s with names := ["x"] }) initial [t] ≠ plain initial t := by
  decide

theorem lookahead_counterexample :
    let t : Token := ⟨"x", 1, 2, 0⟩
    t.stop ≤ 1 ∧ (plain initial t).high > 1 := by
  decide

run_cmd do
  for name in [``batch_sound, ``length_sound, ``signature_counterexample, ``lookahead_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveLexer
