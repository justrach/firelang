import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveScan

-- A declaration's local coordinates start at three independent bases.
-- Field classification, bounds and the absence of machine overflow are
-- obligations of the implementation. A scalar can look like a pointer.
structure Bases where
  arena : Nat
  source : Nat
  literal : Nat

inductive Cell where
  | arena (n : Nat)
  | source (n : Nat)
  | literal (n : Nat)
  | builtin (n : Nat)
  | null
  | scalar (n : Nat)
  deriving DecidableEq

def encode (b : Bases) : Cell → Cell
  | .arena n => .arena (n + b.arena)
  | .source n => .source (n + b.source)
  | .literal n => .literal (n + b.literal)
  | other => other

def relocate (old new : Bases) : Cell → Cell
  | .arena n => .arena (n - old.arena + new.arena)
  | .source n => .source (n - old.source + new.source)
  | .literal n => .literal (n - old.literal + new.literal)
  | other => other

theorem relocate_sound (old new : Bases) (c : Cell) :
    relocate old new (encode old c) = encode new c := by
  cases c <;> simp [relocate, encode]

-- Model a deterministic parser after fixing its entry state. Its path
-- can depend on earlier observations. We assume every source read and
-- ByteBuf query, including misses, appears on this path. Offsets are
-- relative to the start of the observed window. A read at EOF gives none.
structure Input where
  bytes : List UInt8
  visible : List UInt8 → Bool

inductive Parser where
  | done (records : List Cell)
  | read (offset : Nat) (next : Option UInt8 → Parser)
  | lookup (name : List UInt8) (next : Bool → Parser)

def parse (s : Input) : Parser → List Cell
  | .done rs => rs
  | .read i k => parse s (k s.bytes[i]?)
  | .lookup name k => parse s (k (s.visible name))

def high (s : Input) : Parser → Nat
  | .done _ => 0
  | .read i k => max (i + 1) (high s (k s.bytes[i]?))
  | .lookup name k => high s (k (s.visible name))

def queries (s : Input) : Parser → List (List UInt8)
  | .done _ => []
  | .read i k => queries s (k s.bytes[i]?)
  | .lookup name k => name :: queries s (k (s.visible name))

-- Only the old path is known at reuse time. Agreement on this path
-- suffices even if unrelated signatures or later source bytes changed.
theorem replay_sound {State : Type} (parser : State → Parser) (before after : State)
    (old new : Bases) (s t : Input)
    (state : before = after)
    (bytes : ∀ i < high s (parser before), s.bytes[i]? = t.bytes[i]?)
    (names : ∀ n ∈ queries s (parser before), s.visible n = t.visible n) :
    ((parse s (parser before)).map (encode old)).map (relocate old new) =
      (parse t (parser after)).map (encode new) := by
  subst after
  generalize parser before = p at *
  induction p with
  | done rs => simp [parse, List.map_map, Function.comp_def, relocate_sound]
  | read i k ih =>
    simp only [high] at bytes
    have same := bytes i (Nat.lt_of_lt_of_le (Nat.lt_succ_self i) (Nat.le_max_left _ _))
    simp only [parse, ← same]
    exact ih _ (fun j h => bytes j (Nat.lt_of_lt_of_le h (Nat.le_max_right _ _))) names
  | lookup n k ih =>
    simp only [queries, List.mem_cons] at names
    have same := names n (.inl rfl)
    simp only [parse, ← same]
    exact ih _ bytes (fun m h => names m (.inr h))

-- An insertion can grow source while shrinking the arena. Applying the
-- arena displacement to a source position then corrupts the token.
theorem wrong_base_counterexample :
    let old : Bases := ⟨100, 120, 0⟩
    let new : Bases := ⟨96, 127, 0⟩
    relocate old new (.source 122) ≠ .source (122 - old.arena + new.arena) := by
  decide

theorem visibility_counterexample :
    let p := Parser.lookup [120] (fun found => .done [.scalar (if found then 1 else 0)])
    let s : Input := ⟨[120], fun _ => false⟩
    let t : Input := ⟨[120], fun _ => true⟩
    s.bytes = t.bytes ∧ parse s p ≠ parse t p := by
  decide

theorem eof_counterexample :
    let p := Parser.read 1 (fun c => .done [.scalar (if c.isSome then 1 else 0)])
    let s : Input := ⟨[120], fun _ => false⟩
    let t : Input := ⟨[120, 121], fun _ => false⟩
    s.bytes = t.bytes.take 1 ∧ parse s p ≠ parse t p := by
  decide

run_cmd do
  for name in [``relocate_sound, ``replay_sound, ``wrong_base_counterexample,
               ``visibility_counterexample, ``eof_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveScan
