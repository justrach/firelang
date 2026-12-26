import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model the interface between native symbol resolution and executable
-- emission. Assumes complete tracking of toolchain, runtime, flags and
-- dependencies. For eligible two-level images the linker uses the same
-- versioned strong bindings and current object for both inputs. This is
-- not a proof of Mach-O parsing, SDK semantics or the platform linker.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveFastLink

abbrev Bytes := List UInt8

structure Key where
  environment : Bytes
  imports : List String
  deriving DecidableEq

structure Bindings where
  arch : Nat
  current : Nat
  compatibility : Nat
  strong : List String
  deriving DecidableEq

structure Receipt where
  key : Key
  interface : Bindings
  linked : Bytes
  probe : Option Bytes

abbrev Resolve := Key → Bindings
abbrev Emit := Bytes → Bytes → Bindings → Bytes

def armed (r : Receipt) (k : Key) : Prop :=
  k = r.key ∧ r.probe = some r.linked

instance (r : Receipt) (k : Key) : Decidable (armed r k) := by
  unfold armed
  infer_instance

-- Failed or ineligible probes, changed imports, failed compact links and
-- mismatched bindings are all direct fallbacks to the SDK.
def build (sdk : Resolve) (emit : Emit) (r : Receipt) (k : Key)
    (obj : Bytes) (candidate : Option Bindings) : Bytes :=
  if armed r k ∧ candidate = some r.interface then
    emit k.environment obj r.interface
  else
    emit k.environment obj (sdk k)

theorem link_sound (sdk : Resolve) (emit : Emit) (r : Receipt) (k : Key)
    (obj : Bytes) (candidate : Option Bindings)
    (captured : r.interface = sdk r.key) :
    build sdk emit r k obj candidate = emit k.environment obj (sdk k) := by
  unfold build
  split
  · rename_i hit
    rw [captured, hit.1.1]
  · rfl

theorem reject_changed (sdk : Resolve) (emit : Emit) (r : Receipt) (k : Key)
    (obj : Bytes) (candidate : Option Bindings)
    (bad : k.imports ≠ r.key.imports ∨ k.environment ≠ r.key.environment ∨
      r.probe ≠ some r.linked ∨ candidate ≠ some r.interface) :
    build sdk emit r k obj candidate = emit k.environment obj (sdk k) := by
  unfold build
  split
  · rename_i hit
    obtain ⟨⟨rfl, probe⟩, iface⟩ := hit
    simp [probe, iface] at bad
  · rfl

-- An import change must use the SDK. That new SDK link may confirm the
-- same calibrated host interface under the unchanged toolchain.
theorem refresh_sound (sdk : Resolve) (emit : Emit) (r : Receipt)
    (imports : List String) (obj : Bytes) (candidate : Option Bindings)
    (confirmed : r.interface = sdk {r.key with imports}) :
    let k := {r.key with imports}
    build sdk emit {r with key := k} k obj candidate = emit k.environment obj (sdk k) := by
  exact link_sound sdk emit {r with key := {r.key with imports}} _ obj candidate confirmed

-- A matching application import list alone cannot stand in for versioned
-- binding identity. Reusing the first image also loses a changed body.
def sample (version : Nat) : Bindings := ⟨1, version, 1, ["_printf"]⟩
def showVersion : Emit := fun _ obj b => obj ++ [b.current.toUInt8]

theorem version_counterexample :
    (sample 2).strong = (sample 3).strong ∧
    showVersion [] [1] (sample 2) ≠ showVersion [] [1] (sample 3) := by decide

theorem object_counterexample :
    showVersion [] [1] (sample 2) ≠ showVersion [] [2] (sample 2) := by decide

run_cmd do
  for name in [``link_sound, ``reject_changed, ``refresh_sound, ``version_counterexample, ``object_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveFastLink
