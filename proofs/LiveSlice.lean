import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveSlice

-- At one query in one logic and scope, α can represent a whole function
-- interpretation. A right-hand side is a total function of its listed inputs.
-- Fixed constraints, including prelude, pinned assertions and query, stay.
-- The model assumes faithful dependencies, scope and command classification.
inductive Cmd (α : Type) where
  | define (name : Nat) (args : List Nat) (rhs : List α → α)
  | fixed (args : List Nat) (test : List α → Prop)

variable {α : Type}

def Cmd.support : Cmd α → List Nat
  | .define x args _ => x :: args
  | .fixed args _ => args

def Cmd.holds (ρ : Nat → α) : Cmd α → Prop
  | .define x args rhs => ρ x = rhs (args.map ρ)
  | .fixed args test => test (args.map ρ)

-- live includes pinned names and any definitions loaded on earlier queries.
def Cmd.kept (live : Nat → Prop) : Cmd α → Prop
  | .define x _ _ => live x
  | .fixed _ _ => True

-- Store the newest command first. Each defined name is fresh for the
-- entire preceding context and its own body. This gives a topological order.
def Fresh : List (Cmd α) → Prop
  | [] => True
  | .fixed _ _ :: cs => Fresh cs
  | .define x args _ :: cs =>
    Fresh cs ∧ x ∉ args ∧ ∀ c ∈ cs, x ∉ c.support

def Closed (cs : List (Cmd α)) (live : Nat → Prop) : Prop :=
  ∀ c ∈ cs, c.kept live → ∀ x ∈ c.support, live x

def Full (cs : List (Cmd α)) (ρ : Nat → α) : Prop :=
  ∀ c ∈ cs, c.holds ρ

def Slice (cs : List (Cmd α)) (live : Nat → Prop) (ρ : Nat → α) : Prop :=
  ∀ c ∈ cs, c.kept live → c.holds ρ

theorem transport (c : Cmd α) {ρ τ : Nat → α}
    (same : ∀ x ∈ c.support, τ x = ρ x) (h : c.holds ρ) : c.holds τ := by
  cases c with
  | fixed args test =>
    change test (args.map τ)
    rw [List.map_congr_left (l := args) same]
    exact h
  | define name args rhs =>
    have eq : args.map τ = args.map ρ :=
      List.map_congr_left fun x hx => same x (List.mem_cons_of_mem _ hx)
    change τ name = rhs (args.map τ)
    rw [eq, same name (by simp [Cmd.support])]
    exact h

-- Extend a model of the slice oldest command first. For a deferred symbol,
-- choose exactly the value of its body in the already extended environment.
theorem extend_model {cs : List (Cmd α)} {live : Nat → Prop} {ρ : Nat → α}
    (fresh : Fresh cs) (closed : Closed cs live) (h : Slice cs live ρ) :
    ∃ τ, Full cs τ ∧ ∀ x, live x → τ x = ρ x := by
  induction cs with
  | nil => exact ⟨ρ, by simp [Full], fun _ _ => rfl⟩
  | cons c cs ih =>
    have prior : Fresh cs := by
      cases c with
      | fixed => exact fresh
      | define => exact fresh.1
    obtain ⟨τ, full, same⟩ := ih prior
      (fun d hd => closed d (List.mem_cons_of_mem _ hd))
      (fun d hd => h d (List.mem_cons_of_mem _ hd))
    by_cases kept : c.kept live
    · refine ⟨τ, ?_, same⟩
      intro d hd
      rcases List.mem_cons.mp hd with rfl | hd
      · exact transport d (fun x hx => same x (closed d (by simp) kept x hx))
          (h d (by simp) kept)
      · exact full d hd
    cases c with
    | fixed => exact False.elim (kept trivial)
    | define name args rhs =>
      let σ := fun x => if x = name then rhs (args.map τ) else τ x
      have away : ∀ x, x ≠ name → σ x = τ x := fun x hx => by simp [σ, hx]
      refine ⟨σ, ?_, ?_⟩
      · intro d hd
        rcases List.mem_cons.mp hd with rfl | hd
        · have eq : args.map σ = args.map τ := List.map_congr_left fun x hx =>
            away x (fun e => fresh.2.1 (e ▸ hx))
          change σ name = rhs (args.map σ)
          rw [eq]
          simp [σ]
        · exact transport d (fun x hx => away x (fun e => fresh.2.2 d hd (e ▸ hx))) (full d hd)
      · intro x hx
        exact (away x (fun e => kept (show live name from e ▸ hx))).trans (same x hx)

-- The same visible assignment admits a full model iff it admits a sliced
-- model. Invisible names are unconstrained in a sliced valuation.
theorem slice_iff {cs : List (Cmd α)} {live : Nat → Prop}
    (fresh : Fresh cs) (closed : Closed cs live) (ρ : Nat → α) :
    Slice cs live ρ ↔ ∃ τ, Full cs τ ∧ ∀ x, live x → τ x = ρ x := by
  refine ⟨extend_model fresh closed, ?_⟩
  rintro ⟨τ, full, same⟩ c hc kept
  exact transport c (fun x hx => (same x (closed c hc kept x hx)).symm) (full c hc)

-- Restoring definitions before a later query preserves every old model
-- on previously visible names. The new query itself must still be solved.
theorem reintroduce {cs : List (Cmd α)} {live : Nat → Prop} {ρ : Nat → α}
    (fresh : Fresh cs) (closed : Closed cs live) (h : Slice cs live ρ)
    (next : Nat → Prop) : ∃ τ, Slice cs next τ ∧ ∀ x, live x → τ x = ρ x := by
  obtain ⟨τ, full, same⟩ := extend_model fresh closed h
  exact ⟨τ, fun c hc _ => full c hc, same⟩

-- The query sees only symbol 1. Its definition needs symbol 0.
theorem missing_dependency :
    let cs : List (Cmd Bool) := [.fixed [1] (· = [true]),
      .define 1 [0] (fun xs => xs.headD false), .define 0 [] (fun _ => false)]
    Fresh cs ∧ (∃ ρ, Slice cs (· = 1) ρ) ∧ ¬ ∃ τ, Full cs τ := by
  dsimp
  refine ⟨by simp [Fresh, Cmd.support], ⟨fun _ => true, ?_⟩, ?_⟩
  · simp [Slice, Cmd.kept, Cmd.holds]
  · rintro ⟨τ, h⟩
    simp [Full, Cmd.holds] at h
    nomatch (h.1.symm.trans (h.2.1.trans h.2.2))

theorem reused_name :
    let cs : List (Cmd Bool) := [.define 0 [] (fun _ => true), .define 0 [] (fun _ => false)]
    Closed cs (fun _ => False) ∧ (∃ ρ, Slice cs (fun _ => False) ρ) ∧ ¬ ∃ τ, Full cs τ := by
  dsimp
  refine ⟨by simp [Closed, Cmd.kept], ⟨fun _ => true, by simp [Slice, Cmd.kept]⟩, ?_⟩
  rintro ⟨τ, h⟩
  simp [Full, Cmd.holds] at h

-- Each generated constant owns a sort and all of its unary facts. Interpret
-- the shared vocabulary (including length functions) once. Equal groups
-- then have the same predicate on values. The implementation must establish
-- this equality by comparing the sort and facts modulo the self-name.
structure Group (α : Type) where
  sortId : Nat
  facts : α → Prop

def Group.holds (g : Group α) (inSort : Nat → α → Prop) (v : α) : Prop :=
  inSort g.sortId v ∧ g.facts v

def Witnesses (bank : Nat → Option (Group α)) (live : Nat → Prop) (w : Nat → Nat) : Prop :=
  ∀ x g, bank x = some g → ¬live x → live (w x) ∧ bank (w x) = some g

def Constants (bank : Nat → Option (Group α)) (inSort : Nat → α → Prop)
    (live : Nat → Prop) (ρ : Nat → α) : Prop :=
  ∀ x g, bank x = some g → live x → g.holds inSort (ρ x)

-- First give each omitted constant a value from its retained witness.
-- Then reconstruct deferred definitions, preserving all constant values.
-- Any constant that enters the dependency closure on the next query has
-- its own entry in the new live set. The copy imposes no equality on it.
theorem witness_iff {cs : List (Cmd α)} {live : Nat → Prop} {bank : Nat → Option (Group α)}
    {w : Nat → Nat} (fresh : Fresh cs) (closed : Closed cs live)
    (separate : ∀ x args rhs, Cmd.define x args rhs ∈ cs → bank x = none)
    (witness : Witnesses bank live w) (inSort : Nat → α → Prop) (ρ : Nat → α) :
    Slice cs live ρ ∧ Constants bank inSort live ρ ↔
      ∃ τ, Full cs τ ∧ Constants bank inSort (fun _ => True) τ ∧
        ∀ x, live x → τ x = ρ x := by
  classical
  constructor
  · rintro ⟨sliced, valid⟩
    let σ := fun x => if live x then ρ x else ρ (w x)
    let protect := fun x => live x ∨ bank x ≠ none
    have same : ∀ x, live x → σ x = ρ x := fun x hx => by simp [σ, hx]
    have old : ∀ c ∈ cs, c.kept protect → c.kept live := by
      intro c hc kept
      cases c with
      | fixed => trivial
      | define x args rhs => exact kept.resolve_right (fun h => h (separate x args rhs hc))
    have closed' : Closed cs protect := fun c hc kept x hx =>
      Or.inl (closed c hc (old c hc kept) x hx)
    have sliced' : Slice cs protect σ := fun c hc kept =>
      transport c (fun x hx => same x (closed c hc (old c hc kept) x hx))
        (sliced c hc (old c hc kept))
    obtain ⟨τ, full, unchanged⟩ := extend_model fresh closed' sliced'
    refine ⟨τ, full, ?_, fun x hx => (unchanged x (Or.inl hx)).trans (same x hx)⟩
    intro x g member _
    rw [unchanged x (Or.inr (by simp [member]))]
    by_cases hx : live x
    · rw [same x hx]
      exact valid x g member hx
    obtain ⟨hw, hg⟩ := witness x g member hx
    simpa [σ, hx] using valid (w x) g hg hw
  · rintro ⟨τ, full, valid, same⟩
    refine ⟨(slice_iff fresh closed ρ).mpr ⟨τ, full, same⟩, ?_⟩
    intro x g member hx
    rw [← same x hx]
    exact valid x g member trivial

-- In this interpretation every value has length zero. A witness for that
-- length cannot satisfy a hidden constant's distinct length requirement.
theorem mismatched_facts :
    let len : Bool → Nat := fun _ => 0
    let bank : Nat → Option (Group Bool) := fun x =>
      if x < 2 then some ⟨0, fun v => len v = x⟩ else none
    let inSort : Nat → Bool → Prop := fun _ _ => True
    (∃ ρ, Constants bank inSort (· = 0) ρ) ∧
      ¬ ∃ τ, Constants bank inSort (fun _ => True) τ := by
  dsimp
  constructor
  · refine ⟨fun _ => false, ?_⟩
    rintro x g member rfl
    simp at member
    subst g
    exact ⟨trivial, trivial⟩
  · rintro ⟨τ, valid⟩
    have impossible := valid 1 ⟨0, fun _ => 0 = 1⟩ (by simp) trivial
    exact Nat.zero_ne_one impossible.2

-- Equal unary requirements do not imply equality of two observed values.
theorem observed_distinct :
    let bank : Nat → Option (Group Bool) := fun _ => some ⟨0, fun _ => True⟩
    ∃ ρ, Constants bank (fun _ _ => True) (fun _ => True) ρ ∧ ρ 0 ≠ ρ 1 := by
  refine ⟨fun x => decide (x = 0), ?_, by decide⟩
  simp [Constants, Group.holds]

run_cmd do
  for name in [``transport, ``extend_model, ``slice_iff, ``reintroduce, ``missing_dependency, ``reused_name,
               ``witness_iff, ``mismatched_facts, ``observed_distinct] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveSlice
