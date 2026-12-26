import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveArena

-- A cell index is computed using the compiler's wrapping word addition.
-- An unchecked read is sound only after the *result* of that addition has
-- been checked. The model assumes word-aligned, faithful access to the
-- 64 MiB arena, one immutable root per compilation and ordinary evaluation
-- of source values. It makes no claim about parsing the compiler source.
abbrev Memory := Nat → Nat

def index (base field : Nat) : Nat := (base + field) % 2^64

def read (mem : Memory) (i : Nat) : Option Nat :=
  if i < 8388608 then some (mem (8*i)) else none

def inlineRead (mem : Memory) (base field : Nat) : Option Nat :=
  let i := index base field
  if i ≥ 8388608 then read mem i else some (mem (8*i))

theorem read_sound (mem : Memory) (base field : Nat) :
    inlineRead mem base field = read mem (index base field) := by
  unfold inlineRead
  dsimp
  split
  · rfl
  · rename_i h
    simp [read, Nat.lt_of_not_ge h]

theorem checked_range (i : Nat) (small : i < 8388608) : 8*i + 8 ≤ 67108864 := by
  omega

theorem constant_read (mem : Memory) (cell : Nat) (small : cell < 1024) :
    read mem cell = some (mem (8*cell)) := by
  have safe : cell < 8388608 := by omega
  simp [read, safe]

-- A store returns its value as well as the new memory. An operand can
-- itself change the arena. Invoke it once before the write in either case.
def store (cell : Nat) (result : Nat × Memory) : Nat × Memory :=
  (result.1, fun b => if b = 8*cell then result.1 else result.2 b)

def put (cell : Nat) (result : Nat × Memory) : Option (Nat × Memory) :=
  if cell = 0 ∨ cell ≥ 8388608 then none else some (store cell result)

theorem store_sound (cell : Nat) (positive : 0 < cell) (small : cell < 1024)
    (value : Memory → Nat × Memory) (mem : Memory) :
    put cell (value mem) = some (store cell (value mem)) := by
  unfold put
  split
  · omega
  · rfl

theorem field_counterexample :
    (8388607 : Nat) < 8388608 ∧
    read (fun _ => 0) (index 8388607 1) ≠ some 0 := by decide

theorem zero_write_counterexample :
    put 0 (1, fun _ => 0) ≠ some (store 0 (1, fun _ => 0)) := by
  simp [put]

run_cmd do
  for name in [``read_sound, ``checked_range, ``constant_read, ``store_sound,
               ``field_counterexample, ``zero_write_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveArena
