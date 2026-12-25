import Std
import Lean

/-!
# Frame-path peepholes (`x64.fire`, `xgenerate.fire`, `xloop.fire`)

* `xLast` / `aJ`: a load right after a store of the same slot reads the register instead.
* `aJx`: the store itself is deleted too. Sound only if the slot is not read again.
  `let` clears `cell(287)`, so named variables keep their store; temporaries are read once.
* `xJc`: a condition jumps directly instead of making 0 or 1 first.
* `xlBI`: `jcc L; jmp M; L:` becomes `jncc M`. Sound only if no other jump lands on the
  `jmp`. `xPatch` records the last landing place in `cell(289)`.
* `xSwap`: self-call arguments are stored without temporaries, except where a later
  argument still reads the parameter.

These are statements about models of the passes. Nothing here reads `bootstrap/*.fire`.
-/

set_option autoImplicit false

namespace Fire.X64Peephole

abbrev Word := BitVec 64

/-- Registers and frame slots. -/
structure State where
  reg : Nat → Word
  slot : Nat → Word

inductive Instr where
  | store (s r : Nat)
  | load (r s : Nat)
  | move (d r : Nat)

def set (f : Nat → Word) (k : Nat) (v : Word) : Nat → Word := fun i => if i = k then v else f i

def step (σ : State) : Instr → State
  | .store s r => { σ with slot := set σ.slot s (σ.reg r) }
  | .load r s => { σ with reg := set σ.reg r (σ.slot s) }
  | .move d r => { σ with reg := set σ.reg d (σ.reg r) }

def run (σ : State) (p : List Instr) : State := p.foldl step σ

/-- `mov [s], r; mov d, [s]` is `mov [s], r; mov d, r`. -/
theorem reload_sound (σ : State) (s r d : Nat) :
    run σ [.store s r, .load d s] = run σ [.store s r, .move d r] := by
  simp [run, step, set]

/-- Deleting the store as well changes nothing but that slot. -/
theorem deleteStore_sound (σ : State) (s r d : Nat) :
    (run σ [.move d r]).reg = (run σ [.store s r, .load d s]).reg ∧
      ∀ t, t ≠ s → (run σ [.move d r]).slot t = (run σ [.store s r, .load d s]).slot t := by
  constructor
  · simp [run, step, set]
  · intro t ht; simp [run, step, set, ht]

/-- `let x := e; x * x` without clearing `cell(287)`: the second read finds the old slot. -/
theorem deleteStore_readTwice_unsound : ∃ (σ : State) (s r d d' : Nat),
    (run σ [.move d r, .load d' s]).reg ≠ (run σ [.store s r, .load d s, .load d' s]).reg := by
  refine ⟨⟨fun _ => 7#64, fun _ => 0#64⟩, 0, 0, 0, 1, ?_⟩
  intro h
  have := congrFun h 1
  simp [run, step, set] at this

/-- An instruction in between may change the register: the pair has to be adjacent. -/
theorem reload_notAdjacent_unsound : ∃ (σ : State) (s r q d : Nat),
    (run σ [.store s r, .move r q, .move d r]).reg ≠ (run σ [.store s r, .move r q, .load d s]).reg := by
  refine ⟨⟨fun i => if i = 0 then 7#64 else 9#64, fun _ => 0#64⟩, 0, 0, 1, 2, ?_⟩
  intro h
  have := congrFun h 2
  simp [run, step, set] at this

/-- A jump that lands on the load arrives with another register value. -/
theorem reload_atLabel_unsound : ∃ (σ : State) (s r d : Nat),
    (run σ [.move d r]).reg ≠ (run σ [.load d s]).reg := by
  refine ⟨⟨fun _ => 7#64, fun _ => 0#64⟩, 0, 0, 1, ?_⟩
  intro h
  have := congrFun h 1
  simp [run, step, set] at this

/-- `xPair` loads two different slots; doing the second one first gives the same registers. -/
theorem pair_order_sound (σ : State) (f g : Nat) :
    (run σ [.load 1 g, .load 0 f]).reg = (run σ [.load 0 f, .load 1 g]).reg := by
  funext i
  simp only [run, step, set, List.foldl]
  by_cases h0 : i = 0 <;> by_cases h1 : i = 1 <;> simp_all

/-! ## Jumping conditions -/

inductive Cond where
  | atom (p : Bool)
  | not (a : Cond)
  | and (a b : Cond)
  | or (a b : Cond)

def Cond.eval : Cond → Bool
  | .atom p => p
  | .not a => !a.eval
  | .and a b => a.eval && b.eval
  | .or a b => a.eval || b.eval

/-- `xJc e s`: does control leave through the jump list when the exit value is `s`?
`false` means that it falls through. The two connective cases follow the compiler. -/
def Cond.jumps : Cond → Bool → Bool
  | .atom p, s => p == s
  | .not a, s => a.jumps (!s)
  | .and a b, false => a.jumps false || b.jumps false
  | .and a b, true => !a.jumps false && b.jumps true
  | .or a b, true => a.jumps true || b.jumps true
  | .or a b, false => !a.jumps true && b.jumps false

/-- Control jumps exactly when the condition has the exit value. -/
theorem jumps_sound (c : Cond) (s : Bool) : c.jumps s = (c.eval == s) := by
  induction c generalizing s with
  | atom p => rfl
  | not a ih => simp only [Cond.jumps, Cond.eval, ih]; cases a.eval <;> cases s <;> rfl
  | and a b iha ihb =>
    cases s <;> simp only [Cond.jumps, Cond.eval, iha, ihb] <;> cases a.eval <;> cases b.eval <;> rfl
  | or a b iha ihb =>
    cases s <;> simp only [Cond.jumps, Cond.eval, iha, ihb] <;> cases a.eval <;> cases b.eval <;> rfl

/-- Not for floating point: with a NaN both `a < b` and `b <= a` are false, so `xJc` keeps
SETcc there. Here `none` is an unordered comparison. -/
theorem flipFloat_unsound : ∃ o : Option Bool, (o == some true) = false ∧ (o == some false) = false :=
  ⟨none, by decide, by decide⟩

/-! ## `jcc L; jmp M; L:` as `jncc M` -/

inductive Entry where
  /-- Control reaches the `jcc`, with this value of its condition. -/
  | top (taken : Bool)
  /-- Another jump lands behind the `jcc`, on the `jmp`. -/
  | landing

/-- `true` means that control ends at `M`. -/
def original : Entry → Bool
  | .top taken => !taken
  | .landing => true

/-- After fusion the only code left is `jncc M`, and `L` follows it. -/
def fused : Entry → Bool
  | .top taken => !taken
  | .landing => false

theorem fuse_sound (e : Entry) (h : e ≠ .landing) : fused e = original e := by
  cases e with
  | top _ => rfl
  | landing => exact absurd rfl h

/-- `x != 0 || z = 1` in `bench/check_hbench.py` (`tNe`) took this path without `cell(289)`. -/
theorem fuse_landing_unsound : ∃ e : Entry, fused e ≠ original e := ⟨.landing, by decide⟩

/-! ## Self-call arguments without temporaries -/

/-- Parameters `p` get the values of slots `a`, one after the other. -/
def assign (σ : Nat → Word) : List (Nat × Nat) → Nat → Word
  | [] => σ
  | (p, a) :: rest => assign (set σ p (σ a)) rest

/-- If no later argument reads an earlier parameter, order does not matter:
every parameter gets the value its argument had at the start. -/
theorem assign_sound (σ : Nat → Word) (l : List (Nat × Nat))
    (hread : l.Pairwise fun x y => y.2 ≠ x.1) (hdst : l.Pairwise fun x y => y.1 ≠ x.1) :
    ∀ x ∈ l, assign σ l x.1 = σ x.2 := by
  have keep : ∀ (l : List (Nat × Nat)) (τ : Nat → Word) (k : Nat),
      (∀ y ∈ l, y.1 ≠ k) → assign τ l k = τ k := by
    intro l
    induction l with
    | nil => intros; rfl
    | cons y ys ih =>
      intro τ k h
      rw [assign, ih _ _ fun z hz => h z (List.mem_cons_of_mem _ hz)]
      simp [set, Ne.symm (h y List.mem_cons_self)]
  induction l generalizing σ with
  | nil => intro x hx; cases hx
  | cons y ys ih =>
    rw [List.pairwise_cons] at hread hdst
    intro x hx
    rcases List.mem_cons.mp hx with rfl | hx
    · rw [assign, keep ys _ _ fun z hz => hdst.1 z hz]; simp [set]
    · rw [assign, ih _ hread.2 hdst.2 x hx]; simp [set, hread.1 x hx]

/-- `f(b, a)`: writing `a` first loses the value that the second argument needs. -/
theorem assign_swap_unsound : ∃ (σ : Nat → Word) (l : List (Nat × Nat)),
    (∃ x ∈ l, assign σ l x.1 ≠ σ x.2) :=
  ⟨fun i => if i = 0 then 1#64 else 2#64, [(0, 1), (1, 0)], (1, 0), by simp, by decide⟩

/-- xSwap saves a value in a private temporary exactly when the parameter changes
and a later argument still reads its old value. This model uses σ a to represent
the saved word. xClash compares homes, so two uses of the same home alias. -/
def staged (σ : Nat → Word) : List (Nat × Nat) → Nat → Word
  | [] => σ
  | (p, a) :: rest =>
    if p ≠ a ∧ p ∈ rest.map Prod.snd then set (staged σ rest) p (σ a)
    else staged (set σ p (σ a)) rest

theorem staged_keeps (l : List (Nat × Nat)) (σ : Nat → Word) (k : Nat)
    (h : ∀ y ∈ l, y.1 ≠ k) : staged σ l k = σ k := by
  induction l generalizing σ with
  | nil => rfl
  | cons y ys ih =>
    have hn := Ne.symm (h y List.mem_cons_self)
    have ht : ∀ z ∈ ys, z.1 ≠ k := fun z hz => h z (List.mem_cons_of_mem _ hz)
    rw [staged]
    split
    · simp only [set, ite_eq_right hn, ih _ ht]
    · rw [ih _ ht]; simp [set, hn]

/-- Selective staging also handles cycles and repeated sources. -/
theorem staged_sound (σ : Nat → Word) (l : List (Nat × Nat))
    (hdst : l.Pairwise fun x y => y.1 ≠ x.1) :
    ∀ x ∈ l, staged σ l x.1 = σ x.2 := by
  induction l generalizing σ with
  | nil => intro x hx; cases hx
  | cons y ys ih =>
    rw [List.pairwise_cons] at hdst
    intro x hx
    rw [staged]
    split
    · rcases List.mem_cons.mp hx with rfl | hx
      · simp [set]
      · simp only [set, ite_eq_right (hdst.1 x hx), ih _ hdst.2 x hx]
    · rename_i clear
      rcases List.mem_cons.mp hx with rfl | hx
      · rw [staged_keeps ys _ _ hdst.1]; simp [set]
      · rw [ih _ hdst.2 x hx]
        by_cases same : x.2 = y.1
        · have h : y.1 = y.2 := by
            apply Classical.byContradiction
            intro ne
            exact clear ⟨ne, List.mem_map.mpr ⟨x, hx, same⟩⟩
          simp [set, same, h]
        · simp [set, same]

/-- If the homes of two parameters alias, no staging order can give the
shared home two different results. -/
theorem staged_alias_unsound : ∃ (σ : Nat → Word) (l : List (Nat × Nat)),
    (∃ x ∈ l, staged σ l x.1 ≠ σ x.2) :=
  ⟨fun i => if i = 0 then 1#64 else 2#64, [(0, 1), (0, 0)], (0, 0), by simp, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let mut count : Nat := 0
  for (name, info) in (← Lean.getEnv).constants.map₂.toList do
    if let .thmInfo _ := info then
      count := count + 1
      for ax in ← Lean.collectAxioms name do
        unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
          throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.X64Peephole: no theorem uses a forbidden axiom ({count} checked, with generated ones)"

run_cmd auditAll

end Fire.X64Peephole
