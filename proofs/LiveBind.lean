import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model of resident native linking for a fixed set of explicit objects,
-- without archives, dead stripping, interposition or weak/indirect names.
-- The binding model assumes strong runtime definitions resolve locally.
-- Names absent from those providers are still resolved by the SDK.
-- The environment contains all link inputs other than the Fire object,
-- including the ordered runtime bytes, SDK dependencies and tools.
-- This does not verify the Mach-O reader, the linker or its filesystem.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveBind

abbrev Bytes := List UInt8

structure Inputs where
  environment : Bytes
  providers : List String
  imports : List String
  deriving DecidableEq

def external (i : Inputs) : List String :=
  i.imports.filter fun name => !(i.providers.contains name)

-- The executable reader returns sorted imports. For different lists
-- the driver's guard also requires no duplicates and checks that every
-- name in the symmetric difference has an unchanged strong definition.
theorem import_projection (a b : Inputs) (same : a.providers = b.providers)
    (oa : a.imports.Pairwise (· ≤ ·)) (ob : b.imports.Pairwise (· ≤ ·))
    (da : a.imports.Nodup) (db : b.imports.Nodup)
    (change : ∀ n, (n ∈ a.imports ∧ n ∉ b.imports) ∨
                   (n ∈ b.imports ∧ n ∉ a.imports) → n ∈ a.providers) :
    external a = external b := by
  unfold external
  apply List.Perm.eq_of_pairwise (le := (· ≤ ·))
    (fun _ _ _ _ h k => Std.le_antisymm h k)
    (List.Pairwise.filter _ oa) (List.Pairwise.filter _ ob)
  apply (List.perm_ext_iff_of_nodup (List.Pairwise.filter _ da) (List.Pairwise.filter _ db)).mpr
  intro n
  simp [← same]
  specialize change n
  grind

abbrev Resolve := Bytes → List String → Bytes
abbrev Emit := Bytes → Bytes → Bytes → Bytes

def canonical (resolve : Resolve) (emit : Emit) (i : Inputs) (obj : Bytes) : Bytes :=
  emit i.environment obj (resolve i.environment (external i))

structure Calibration where
  inputs : Inputs
  bindings : Bytes
  original : Bytes
  probe : Option Bytes

-- Recompute the runtime choice from the new object. Only the names
-- already defined by the same strong providers may enter or leave.
def eligible (c : Calibration) (now : Inputs) (found : List String)
    (candidate : Option Bytes) : Prop :=
  now.environment = c.inputs.environment ∧ now.providers = c.inputs.providers ∧
    external now = external c.inputs ∧ found = now.providers ∧
    c.probe = some c.original ∧ candidate = some c.bindings

instance (c : Calibration) (now : Inputs) (found : List String) (candidate : Option Bytes) :
    Decidable (eligible c now found candidate) := by
  unfold eligible
  infer_instance

def build (resolve : Resolve) (emit : Emit) (c : Calibration) (now : Inputs)
    (obj : Bytes) (found : List String) (candidate : Option Bytes) : Bytes :=
  if eligible c now found candidate then
    emit now.environment obj c.bindings
  else canonical resolve emit now obj

theorem provider_sound (resolve : Resolve) (emit : Emit) (c : Calibration) (now : Inputs)
    (obj : Bytes) (found : List String) (candidate : Option Bytes)
    (captured : c.bindings = resolve c.inputs.environment (external c.inputs)) :
    build resolve emit c now obj found candidate = canonical resolve emit now obj := by
  unfold build
  split
  · rename_i hit
    unfold canonical
    rw [captured, hit.1, hit.2.2.1]
  · rfl

theorem reject_mismatch (resolve : Resolve) (emit : Emit) (c : Calibration) (now : Inputs)
    (obj : Bytes) (found : List String) (candidate : Option Bytes)
    (bad : now.environment ≠ c.inputs.environment ∨ now.providers ≠ c.inputs.providers ∨
           external now ≠ external c.inputs ∨ found ≠ now.providers ∨
           c.probe ≠ some c.original ∨ candidate ≠ some c.bindings) :
    build resolve emit c now obj found candidate = canonical resolve emit now obj := by
  unfold build
  split
  · rename_i hit
    obtain ⟨a, b, d, e, f, g⟩ := hit
    exact False.elim (by simp [a, b, d, e, f, g] at bad)
  · rfl

def old : Inputs := ⟨[1], ["local"], ["host"]⟩
def extra : Inputs := { old with imports := ["host", "local"] }
def absent : Inputs := { extra with providers := [] }
def count : Resolve := fun _ names => [names.length.toUInt8]
def append : Emit := fun _ obj bindings => obj ++ bindings

theorem local_change :
    old.imports ≠ extra.imports ∧ external old = external extra := by decide

-- The same spelling in an import table is not evidence of a definition.
theorem absent_provider_counterexample :
    extra.imports = absent.imports ∧
      canonical count append extra [4] ≠ canonical count append absent [4] := by decide

theorem changed_object_counterexample :
    external old = external extra ∧
      canonical count append old [4] ≠ canonical count append extra [5] := by decide

run_cmd do
  for name in [``import_projection, ``provider_sound, ``reject_mismatch, ``local_change, ``absent_provider_counterexample,
               ``changed_object_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveBind
