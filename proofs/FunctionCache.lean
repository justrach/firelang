import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model of native function reuse. The backend must depend only on the
-- configuration, checked declaration and ordered inputs of its callees.
-- This excludes hidden effects, embedded addresses and unkeyed alignment.
-- The model compares full inputs. It assumes faithful dependency collection,
-- cache storage and digest comparisons. It does not verify those mechanisms.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.FunctionCache

-- A forest of resolved calls, unfolded before inlining. A self-reference is
-- local to its definition. Sharing a callee simply repeats its subtree.
-- Arena numbers can change on every edit. Keep them out of the stored key.
structure Decl where
  source : List UInt8
  metadata : List Nat

inductive Forest where
  | nil
  | cons (arena : Nat) (decl : Decl) (callees rest : Forest)

inductive Key where
  | nil
  | cons (decl : Decl) (callees rest : Key)

def key : Forest → Key
  | .nil => .nil
  | .cons _ d cs ds => .cons d (key cs) (key ds)

-- A fragment can contain both text and relative fixups. The backend may
-- inline a callee, so a call need not survive in the emitted fragment.
variable {Fragment : Type}
abbrev Backend (Fragment : Type) := Nat → Decl → List Fragment → Fragment

def emit (compile : Backend Fragment) (config : Nat) : Forest → List Fragment
  | .nil => []
  | .cons _ d cs ds =>
    compile config d (emit compile config cs) :: emit compile config ds

-- Configuration identifies the compiler, target and global lowering inputs.
-- The same statement covers a single root and a list of its dependencies.
theorem reuse_sound (compile : Backend Fragment) (old new : Forest) (a b : Nat)
    (hit : (a, key old) = (b, key new)) : emit compile a old = emit compile b new := by
  obtain ⟨rfl, eq⟩ := Prod.mk.inj hit
  clear hit
  induction old generalizing new with
  | nil => cases new <;> simp_all [key, emit]
  | cons i d cs ds ihcs ihds =>
    cases new with
    | nil => contradiction
    | cons j e xs ys =>
      obtain ⟨rfl, hcs, hds⟩ := Key.cons.inj eq
      rw [emit, emit, ihcs xs hcs, ihds ys hds]

-- A caller inlines a helper that inlines a constant. Even the immediate
-- helper has identical source and metadata on both builds.
def chain (k : UInt8) : Forest :=
  .cons 1 ⟨[1], []⟩ (.cons 2 ⟨[2], []⟩ (.cons 3 ⟨[k], []⟩ .nil .nil) .nil) .nil

def direct : Forest → List Decl
  | .nil => []
  | .cons _ d _ ds => d :: direct ds

def shallow : Forest → List Decl
  | .nil => []
  | .cons _ d cs _ => d :: direct cs

def inlineFirst : Backend (List UInt8) := fun _ d cs => cs.headD d.source

theorem callee_counterexample :
    shallow (chain 7) = shallow (chain 8) ∧
    emit inlineFirst 0 (chain 7) ≠ emit inlineFirst 0 (chain 8) :=
  ⟨rfl, by decide⟩

-- Fixups use the backend's units. Each pair holds the patch site and a
-- stable target slot resolved in the new layout. The PC bias is zero for an
-- ARM branch word and four for an x86 rel32 displacement field.
abbrev Fixup := Nat × Nat

def place (base : Nat) (f : Fixup) : Fixup := (base + f.1, f.2)
def relative (base : Nat) (f : Fixup) : Fixup := (f.1 - base, f.2)

def patch (addr : Nat → Nat) (bias : Nat) (f : Fixup) : Nat × Int :=
  (f.1, (addr f.2 : Int) - (f.1 + bias : Nat))

theorem rebase_sound (sites : List Fixup) (old new bias : Nat) (addr : Nat → Nat) :
    ((((sites.map (place old)).map (relative old)).map (place new)).map (patch addr bias)) =
    ((sites.map (place new)).map (patch addr bias)) := by
  simp [List.map_map, Function.comp_def, relative, place]

theorem layout_counterexample :
    (patch (fun _ => 100) 4 (place 32 (5, 0))).2 ≠
    (patch (fun _ => 100) 4 (place 40 (5, 0))).2 := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``reuse_sound, ``callee_counterexample, ``rebase_sound, ``layout_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.FunctionCache: audited {thms.length} theorems"

run_cmd auditAll

end Fire.FunctionCache
