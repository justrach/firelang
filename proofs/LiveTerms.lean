import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveTerms

abbrev Bytes := List UInt8

-- Hole indices stand for the variables in preorder. The key includes all
-- concrete operator, type and literal inputs. Name encodings come from the
-- current request. The model assumes complete keys and faithful decoding
-- of approved templates into the following list of pieces.
inductive Piece where
  | text (bytes : Bytes)
  | hole (index : Nat)

def render (ids : Nat → Bytes) : List Piece → Bytes
  | [] => []
  | .text bytes :: rest => bytes ++ render ids rest
  | .hole i :: rest => ids i ++ render ids rest

structure Entry where
  key : Bytes
  pieces : List Piece

-- A record must have been checked before use, even when written earlier
-- in this request. A table index is not sufficient for a match.
def valid (emit : Bytes → (Nat → Bytes) → Bytes) (entry : Entry) : Prop :=
  ∀ ids, render ids entry.pieces = emit entry.key ids

def lookup (key : Bytes) (entry : Option Entry) : Option Entry :=
  match entry with
  | none => none
  | some e => if e.key = key then some e else none

theorem match_sound (emit : Bytes → (Nat → Bytes) → Bytes) (key : Bytes)
    (entry : Option Entry) (e : Entry)
    (checked : ∀ old, entry = some old → valid emit old)
    (hit : lookup key entry = some e) (ids : Nat → Bytes) :
    render ids e.pieces = emit key ids := by
  cases entry with
  | none => contradiction
  | some old =>
    unfold lookup at hit
    simp only at hit
    split at hit
    · rename_i same
      cases hit
      rw [← same]
      exact checked e rfl ids
    · contradiction

theorem local_replay_sound (emit : Bytes → (Nat → Bytes) → Bytes)
    (key : Bytes) (published working : Option Entry)
    (previous : ∀ old, published = some old → valid emit old)
    (completed : ∀ old, working = some old → valid emit old)
    (ids : Nat → Bytes) :
    (match lookup key published with
     | some p => render ids p.pieces
     | none =>
       match lookup key working with
       | some p => render ids p.pieces
       | none => emit key ids) = emit key ids := by
  cases h : lookup key published with
  | some old => exact match_sound emit key published old previous h ids
  | none =>
    cases k : lookup key working with
    | some old => exact match_sound emit key working old completed k ids
    | none => rfl

-- A whole chunk must respect the same bound as sequential appends.
-- This includes substituting the word sort for "~" and rendering a
-- decimal prefix followed by digits. Inputs are the expanded bytes.
def append (limit : Nat) (initial extra : Bytes) : Option Bytes :=
  if initial.length + extra.length ≤ limit then some (initial ++ extra) else none

theorem batch_sound (limit : Nat) (initial a b : Bytes) :
    append limit initial (a ++ b) =
    (append limit initial a).bind (fun next => append limit next b) := by
  unfold append
  by_cases fits : initial.length + a.length ≤ limit
  · simp [fits, Nat.add_assoc, List.append_assoc]
  · have tooLong : ¬initial.length + (a.length + b.length) ≤ limit := by omega
    simp [fits, tooLong]

theorem stale_name_counterexample :
    render (fun _ => [49]) [.text [118], .hole 0] ≠
    render (fun _ => [50]) [.text [118], .hole 0] := by decide

theorem index_counterexample :
    lookup [1] (some ⟨[2], [.text [51]]⟩) = none := by rfl

theorem limit_counterexample :
    append 3 [97] [98, 99] = some [97, 98, 99] ∧
    append 3 [97] [98, 99, 100] = none := by decide

run_cmd do
  for name in [``match_sound, ``local_replay_sound, ``batch_sound,
               ``stale_name_counterexample, ``index_counterexample, ``limit_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveTerms
