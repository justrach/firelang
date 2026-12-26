import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveSites

-- The query and its dependency closure may use two families of opaque
-- site literals. Each family preserves all equalities and inequalities
-- between sites. We assume these finite renamings extend to permutations,
-- the two declarations have the expected signatures, and no pinned
-- constraint observes either function. Other interpretations are fixed.
structure Sorts where
  Site : Type
  Stat : Type
  Buffer : Type
  Words : Type
  Word : Type

structure Model (S : Sorts) where
  stnew : S.Site → S.Stat
  bbcat : S.Site → S.Buffer → S.Words → S.Word → S.Word → S.Word → S.Word

structure Labels (S : Sorts) where
  stat : S.Site → S.Site
  cat : S.Site → S.Site

variable {S : Sorts} {α : Type}

def Inverse (p r : Labels S) : Prop :=
  (∀ n, r.stat (p.stat n) = n) ∧ (∀ n, r.cat (p.cat n) = n)

theorem pattern_preserved (p r : Labels S) (undo : Inverse p r) (x y : S.Site) :
    (p.stat x = p.stat y ↔ x = y) ∧ (p.cat x = p.cat y ↔ x = y) := by
  constructor
  · exact ⟨fun h => (undo.1 x).symm.trans ((congrArg r.stat h).trans (undo.1 y)),
           congrArg p.stat⟩
  · exact ⟨fun h => (undo.2 x).symm.trans ((congrArg r.cat h).trans (undo.2 y)),
           congrArg p.cat⟩

def precompose (m : Model S) (r : Labels S) : Model S :=
  ⟨fun i => m.stnew (r.stat i), fun i => m.bbcat (r.cat i)⟩

-- Only the first argument of each named function is a site. Literal data
-- of the same numerical value remains unchanged. Payloads may themselves
-- contain nested calls and arbitrary other deterministic operations.
inductive Term (S : Sorts) : Type → Type 1 where
  | lit {α : Type} (x : α) : Term S α
  | op {α β γ : Type} (f : α → β → γ) (x : Term S α) (y : Term S β) : Term S γ
  | stnew (i : S.Site) : Term S S.Stat
  | bbcat (i : S.Site) (old : Term S S.Buffer) (src : Term S S.Words)
      (a b c : Term S S.Word) : Term S S.Word

def rename (p : Labels S) {α : Type} : Term S α → Term S α
  | .lit x => .lit x
  | .op f x y => .op f (rename p x) (rename p y)
  | .stnew i => .stnew (p.stat i)
  | .bbcat i old src a b c =>
    .bbcat (p.cat i) (rename p old) (rename p src) (rename p a) (rename p b) (rename p c)

-- rv may be the identity for bit-vectors or the deterministic wrapper
-- around bbcat_ in the integer image. Renaming does not change it.
def eval (m : Model S) (rv : S.Word → S.Word) {α : Type} : Term S α → α
  | .lit x => x
  | .op f x y => f (eval m rv x) (eval m rv y)
  | .stnew i => m.stnew i
  | .bbcat i old src a b c =>
    rv (m.bbcat i (eval m rv old) (eval m rv src) (eval m rv a) (eval m rv b) (eval m rv c))

theorem eval_rename (p r : Labels S) (undo : Inverse p r) (m : Model S)
    (rv : S.Word → S.Word) (e : Term S α) :
    eval (precompose m r) rv (rename p e) = eval m rv e := by
  induction e <;> simp_all [rename, eval, precompose, undo.1, undo.2]

theorem rename_inverse (p r : Labels S) (undo : Inverse p r) (e : Term S α) :
    rename r (rename p e) = e := by
  induction e <;> simp_all [rename, undo.1, undo.2]

def Sat (rv : S.Word → S.Word) (q : Term S Bool) : Prop :=
  ∃ m : Model S, eval m rv q = true

theorem sat_iff (p r : Labels S) (undo : Inverse p r) (redo : Inverse r p)
    (rv : S.Word → S.Word) (q : Term S Bool) :
    Sat rv (rename p q) ↔ Sat rv q := by
  constructor
  · rintro ⟨m, hit⟩
    refine ⟨precompose m p, ?_⟩
    have eq := eval_rename r p redo m rv (rename p q)
    rw [rename_inverse p r undo] at eq
    exact eq.trans hit
  · rintro ⟨m, hit⟩
    exact ⟨precompose m r, (eval_rename p r undo m rv q).trans hit⟩

-- A canonical match stands for identical terms after the two separate
-- renamings. This proves transport in both directions for either verdict.
theorem alias_sound (p r u v : Labels S) (pr : Inverse p r) (rp : Inverse r p)
    (uv : Inverse u v) (vu : Inverse v u) (rv : S.Word → S.Word) (a b : Term S Bool)
    (same : rename p a = rename u b) :
    (Sat rv a ↔ Sat rv b) ∧ (¬ Sat rv a ↔ ¬ Sat rv b) := by
  have eq := sat_iff p r pr rp rv a
  rw [same] at eq
  have both := eq.symm.trans (sat_iff u v uv vu rv b)
  exact ⟨both, not_congr both⟩

private def demo : Sorts := ⟨Bool, Bool, Bool, Bool, Bool⟩

private def witness : Model demo := ⟨id, fun _ _ _ _ _ _ => false⟩

-- Distinct calls can be interpreted differently. Collapsing them into
-- one site would make this satisfiable inequality appear impossible.
theorem merge_counterexample :
    let q : Term demo Bool := .op (fun x y : Bool => x != y) (.stnew false) (.stnew true)
    let collapse : Labels demo := ⟨fun _ => false, id⟩
    Sat id q ∧ ¬ Sat id (rename collapse q) := by
  refine ⟨⟨witness, rfl⟩, ?_⟩
  rintro ⟨m, h⟩
  change (fun x y : Bool => x != y) (m.stnew false) (m.stnew false) = true at h
  generalize (m.stnew false : Bool) = b at h
  cases b <;> contradiction

-- Even a permutation can change satisfiability if a pinned application
-- remains outside the renamed closure. Here the fixed site must be false.
theorem pinned_counterexample :
    let swap : Labels demo := ⟨fun b => !b, id⟩
    let q : Term demo Bool := .stnew true
    let allowed := fun t => ∃ m : Model demo, m.stnew false = false ∧ eval m id t = true
    Inverse swap swap ∧ allowed q ∧ ¬ allowed (rename swap q) := by
  refine ⟨⟨?_, fun _ => rfl⟩, ⟨witness, rfl, rfl⟩, ?_⟩
  · intro n
    cases n <;> rfl
  · rintro ⟨m, h, yes⟩
    change m.stnew false = true at yes
    exact Bool.false_ne_true (h.symm.trans yes)

run_cmd do
  for name in [``pattern_preserved, ``eval_rename, ``rename_inverse, ``sat_iff, ``alias_sound,
               ``merge_counterexample, ``pinned_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveSites
