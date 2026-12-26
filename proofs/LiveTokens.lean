import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveTokens

-- Assume faithful decoding of token spans and of current bucket links.
-- The mask is a rejection filter. Equality compares every spelling byte.
abbrev Text := List UInt8
abbrev Table := List (Text × Nat)

def sumSlots (query : Text) : Table → Nat
  | [] => 0
  | (k,v) :: xs => (if query = k then v else 0) + sumSlots query xs

def firstSlot (query : Text) : Table → Nat
  | [] => 0
  | (k,v) :: xs => if query = k then v else firstSlot query xs

theorem no_match (q : Text) (xs : Table) (miss : q ∉ xs.map Prod.fst) :
    sumSlots q xs = 0 := by
  induction xs with
  | nil => rfl
  | cons kv rest ih =>
    rcases kv with ⟨k,v⟩
    simp only [List.map_cons, List.mem_cons, not_or] at miss
    simp [sumSlots, miss.1, ih miss.2]

theorem disjoint_sound (q : Text) (xs : Table) (distinct : (xs.map Prod.fst).Nodup) :
    firstSlot q xs = sumSlots q xs := by
  induction xs with
  | nil => rfl
  | cons kv rest ih =>
    rcases kv with ⟨k,v⟩
    simp only [List.map_cons, List.nodup_cons] at distinct
    by_cases h : q = k
    · simp [firstSlot, sumSlots, h, no_match k rest distinct.1]
    · simp [firstSlot, sumSlots, h, ih distinct.2]

theorem filter_sound (q : Text) (xs : Table) (mask : Text → Bool)
    (covered : ∀ k ∈ xs.map Prod.fst, mask k = true)
    (distinct : (xs.map Prod.fst).Nodup) :
    (if mask q then firstSlot q xs else 0) = sumSlots q xs := by
  split
  · exact disjoint_sound q xs distinct
  · rename_i rejected
    exact (no_match q xs (fun h => rejected (covered q h))).symm

theorem code_sound (v : Nat) (bound : v < 676) :
    v / 26 < 26 ∧ v % 26 < 26 ∧ v / 26 * 26 + v % 26 = v := by omega

-- The compiler probes the exact local spelling first. Visibility is tested
-- on that first match only, before searching the standard library.
def lookup (key : Text) (xs : Table) : Option Nat :=
  (xs.find? (fun p => p.1 == key)).map Prod.snd

def chain (key : Text) : Table → Option Nat
  | [] => none
  | (k,v) :: xs => if k == key then some v else chain key xs

theorem chain_sound (q : Text) (xs : Table) : chain q xs = lookup q xs := by
  induction xs with
  | nil => rfl
  | cons kv rest ih =>
    rcases kv with ⟨k,v⟩
    unfold lookup at *
    simp only [chain, List.find?_cons, ih]
    cases k == q <;> rfl

def resolve (search : Text → Table → Option Nat) (q : Text) (ordinary library : Table)
    (trusted : Bool) (visible : Nat → Bool) :=
  let hit := search q ordinary
  if trusted || hit.any visible then hit else search ([115,116,100,46] ++ q) library

theorem resolution_sound (q : Text) (xs ys : Table) (sys : Bool) (ok : Nat → Bool) :
    resolve chain q xs ys sys ok = resolve lookup q xs ys sys ok := by
  simp [resolve, chain_sound]

theorem duplicate_counterexample :
    firstSlot [97] [([97],1),([97],2)] ≠ sumSlots [97] [([97],1),([97],2)] := by decide

theorem hidden_counterexample :
    resolve chain [97] [([97],1)] [([115,116,100,46,97],2)] false (fun _ => false)
      ≠ chain [97] [([97],1)] := by decide

run_cmd do
  for name in [``no_match, ``disjoint_sound, ``filter_sound, ``code_sound, ``chain_sound,
               ``resolution_sound, ``duplicate_counterexample, ``hidden_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveTokens
