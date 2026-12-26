import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model of link reuse after a fresh successful compiler request. Matching
-- fingerprints stand for equality of all relevant link inputs. The import
-- list is canonical. Discovery and linking are deterministic functions here.
-- The model assumes complete dependency tracking and faithful storage. It
-- does not verify file observation, object parsing or the platform linker.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveLink

abbrev Bytes := List UInt8

structure Inputs where
  toolchain : Bytes
  runtime : Bytes
  dependencies : Bytes
  imports : List String
  deriving DecidableEq

structure Plan where
  objects : List Bytes
  flags : List String

abbrev Discover := Inputs → Plan
abbrev Link := Plan → Bytes → Option Bytes

structure Receipt where
  inputs : Inputs
  plan : Plan
  main : Bytes
  executable : Bytes

def choosePlan (discover : Discover) (last : Receipt) (now : Inputs) : Plan :=
  if last.inputs = now then last.plan else discover now

theorem plan_sound (discover : Discover) (last : Receipt) (now : Inputs)
    (recorded : last.plan = discover last.inputs) :
    choosePlan discover last now = discover now := by
  unfold choosePlan
  split
  · rename_i same
    rw [recorded, same]
  · rfl

-- Only a retained, matching executable permits the no-link branch. A new
-- object with the same imports still needs relocation by the linker.
def build (discover : Discover) (link : Link) (last : Receipt)
    (now : Inputs) (main : Bytes) (published : Option Bytes) : Option Bytes :=
  if last.inputs = now ∧ last.main = main ∧ published = some last.executable then
    published
  else
    link (choosePlan discover last now) main

theorem build_sound (discover : Discover) (link : Link) (last : Receipt)
    (now : Inputs) (main : Bytes) (published : Option Bytes)
    (recorded : last.plan = discover last.inputs)
    (success : link last.plan last.main = some last.executable) :
    build discover link last now main published = link (discover now) main := by
  unfold build
  split
  · rename_i hit
    obtain ⟨same, object, retained⟩ := hit
    rw [retained, ← same, ← object, ← recorded, success]
  · rw [plan_sound discover last now recorded]

-- For supported imports the canonical shell uses the selected runtime
-- components, plus whether any imports require the SDK instead of a stub.
-- The classifier and command capture must faithfully implement that split.
-- Unsupported imports can require arbitrary additional flags or libraries.
structure Selection where
  sdk : Bool
  parts : List String

abbrev Classify := List String → Option Selection
abbrev Prepare := Bytes → Bytes → Bytes → Selection → Plan

def dispatch (classify : Classify) (prepare : Prepare) (other : Discover) (i : Inputs) : Plan :=
  match classify i.imports with
  | some s => prepare i.toolchain i.runtime i.dependencies s
  | none => other i

-- The linker always receives the new main object even if its undefined
-- symbols have changed within the same supported selection.
theorem direct_sound (classify : Classify) (prepare : Prepare) (other : Discover)
    (last : Receipt) (link : Link) (main : Bytes) (symbols : List String) (s : Selection)
    (recorded : last.plan = dispatch classify prepare other last.inputs)
    (before : classify last.inputs.imports = some s)
    (now : classify symbols = some s) :
    link last.plan main =
      link (dispatch classify prepare other {last.inputs with imports := symbols}) main := by
  rw [recorded]
  simp [dispatch, before, now]

def sdkFlag (imports : List String) : Selection := ⟨!imports.isEmpty, []⟩

theorem stub_counterexample :
    (sdkFlag []).parts = (sdkFlag ["_printf"]).parts ∧
    (sdkFlag []).sdk ≠ (sdkFlag ["_printf"]).sdk := by decide

-- A linker whose executable contains the main object followed by the
-- contents of a dependency. Each omitted guard has a separate witness.
def sample (dep : UInt8) : Inputs := ⟨[], [], [dep], ["print"]⟩
def prepare (i : Inputs) : Plan := ⟨[i.dependencies], []⟩
def assemble (p : Plan) (main : Bytes) : Option Bytes := some (main ++ p.objects.flatten)

theorem object_counterexample :
    assemble (prepare (sample 1)) [2] ≠ assemble (prepare (sample 1)) [3] := by decide

theorem dependency_counterexample :
    (sample 1).imports = (sample 4).imports ∧
    assemble (prepare (sample 1)) [2] ≠ assemble (prepare (sample 4)) [2] := by decide

theorem output_counterexample :
    assemble (prepare (sample 1)) [2] = some [2, 1] ∧
    assemble (prepare (sample 1)) [2] ≠ some [2, 0] := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``plan_sound, ``build_sound, ``direct_sound, ``object_counterexample, ``dependency_counterexample,
    ``output_counterexample, ``stub_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveLink: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LiveLink
