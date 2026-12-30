import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveOrder

-- Model a read of the current, finite arena. The second child of a tag-47
-- node is a chain of arms (gvKC), otherwise it is an expression (gv).
-- A node records the value gf would return and the three-byte "par" test.
-- No assumption is made about the declaration resolved at any site.
inductive Walk where
  | empty
  | arms (body rest : Walk)
  | node (tag decl : Nat) (hasPar : Bool) (arg branch last extra next : Walk)

-- Each trace entry d represents put(d+21,64). The return of a put is
-- discarded by gv. Both the order of the writes and the result matter.
abbrev Trace := List Nat × Nat

def combine (a b : Trace) : Trace := (a.1 ++ b.1, a.2 + b.2)

def mark (k d f : Nat) : Trace :=
  if d ≠ 0 ∧ ((k = 5 ∧ f > 1) ∨ (k = 6 ∧ f % 2 = 1)) then ([d], 0) else ([], 0)

-- Original gv and gvKC. An end marker (126) terminates the sibling walk.
def original : Walk → Nat → Trace
  | .empty, _ => ([], 0)
  | .arms body rest, f => combine (original body f) (original rest f)
  | .node k d par a b c x s, f =>
      if k = 126 then ([], 0) else
      let g := f % 2
      let children := if k < 6 then ([], 0) else
        combine (original a (if k = 6 ∧ par then g + 2 else g)) <|
        combine (original b g) <|
        combine (original c g) (if k = 24 then original x g else ([], 0))
      combine (mark k d f) (combine children (original s f))

-- A read-only certificate. Reject every possible parallel call, including
-- longer names with this prefix. Only reachable links need to be covered.
def quiet : Walk → Bool
  | .empty => true
  | .arms body rest => quiet body && quiet rest
  | .node k _ par a b c x s =>
      if k = 126 then true else
      (if k < 6 then true else
        !(k == 6 && par) && quiet a && quiet b && quiet c &&
          (if k = 24 then quiet x else true)) && quiet s

theorem quiet_zero (w : Walk) (h : quiet w = true) :
    original w 0 = ([], 0) := by
  induction w with
  | empty => rfl
  | arms body rest ib ir =>
      simp only [quiet, Bool.and_eq_true] at h
      simp [original, ib h.1, ir h.2, combine]
  | node k d par a b c x s ia ib ic ix isib =>
      by_cases stop : k = 126
      · simp [original, stop]
      by_cases leaf : k < 6
      · simp [quiet, stop, leaf] at h
        simp [original, stop, leaf, isib h, mark, combine]
      simp only [quiet, stop, leaf, ite_false, Bool.and_eq_true] at h
      obtain ⟨⟨⟨⟨⟨hp, ha⟩, hb⟩, hc⟩, hx⟩, hs⟩ := h
      have noPar : ¬(k = 6 ∧ par = true) := by
        intro pair
        simp [pair.1, pair.2] at hp
      by_cases loop : k = 24
      · simp only [loop, ite_true] at hx
        simp [original, ia ha, ib hb, ic hc, isib hs,
          loop, ix hx, mark, combine]
      · simp [original, stop, leaf, noPar, ia ha, ib hb, ic hc, isib hs,
          loop, mark, combine]

-- 'complete' is false on any failed safety, depth or work-budget check.
def guarded (w : Walk) (f : Nat) (complete : Bool) : Trace :=
  if f = 0 ∧ complete ∧ quiet w then ([], 0) else original w f

theorem guarded_exact (w : Walk) (f : Nat) (complete : Bool) :
    guarded w f complete = original w f := by
  unfold guarded
  split
  · next h => rw [h.1, quiet_zero w h.2.2]
  · rfl

private def name : Walk := .node 5 9 false .empty .empty .empty .empty .empty
private def call : Walk := .node 6 8 false .empty .empty .empty .empty .empty
private def parallel : Walk := .node 6 8 true name .empty .empty .empty .empty

theorem context_counterexample :
    quiet call ∧ original call 1 = ([8], 0) ∧
    quiet name ∧ original name 2 = ([9], 0) := by decide

theorem parallel_counterexample :
    ¬quiet parallel ∧ original parallel 0 = ([9], 0) := by decide

theorem hidden_edge_counterexample :
    let cases := Walk.node 47 0 false .empty (.arms .empty (.arms parallel .empty))
      .empty .empty .empty
    let loop := Walk.node 24 0 false .empty .empty .empty parallel .empty
    let siblings := Walk.node 5 0 false .empty .empty .empty .empty parallel
    ¬quiet cases ∧ original cases 0 = ([9], 0) ∧
    ¬quiet loop ∧ original loop 0 = ([9], 0) ∧
    ¬quiet siblings ∧ original siblings 0 = ([9], 0) := by decide

run_cmd do
  let thms := [``quiet_zero, ``guarded_exact, ``context_counterexample,
               ``parallel_counterexample, ``hidden_edge_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveOrder: audited {thms.length} theorems"

end Fire.LiveOrder
