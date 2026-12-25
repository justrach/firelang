import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness of the general ARM64 path: `cgTry`, `cgLift`, `cgSpill`, `cgTail`
-- and `cgArg` in bootstrap/frame.fire, `cgInst` in bootstrap/generate.fire and `scalarFinish`
-- in bootstrap/scalar.fire. The same evaluator as in register loops, `aB`, compiles the operations.
--
-- A variable has a home that nothing else writes: a register the callee preserves, or a slot
-- of the frame. The invariants:
--   1. `cgLift` loads the variables of a tree that live in slots into x8 and up, or leaves
--      them in the register that still holds the slot (`slotReg`, SlotReg.lean). `aB` starts
--      above all of them. The value is the one of the tree, and no home changes.
--   2. `scalarFinish` lets the last instruction write the target instead of a temporary, if no
--      branch lands behind that instruction. Nothing reads the temporary afterwards: the
--      records of what a register holds are empty here (`lRe` in `cgStart`).
--   3. `cgSpill` leaves an operand for later only if no operand after it has a call.
--   4. `cgTail` writes an argument to its home at once only if no later argument reads that
--      home. The others wait in their argument registers x0..x7 or outgoing slots. The
--      staged model shows that scratch writes cannot disturb those places. An argument
--      can read more homes than the variables in it suggest. With `t := w * 8`, a load at
--      `t` becomes [x11, w, lsl #3] (`loopScaleOf`). `tail_sound` needs a list of the read homes
--      that leaves none out; that is its assumption `Complete`. `cgReads` makes the list, and it
--      follows the same let as `loopScaleOf`. Nothing else here asks what a later expression
--      reads, because no home changes between the start of a round and its arguments.
-- The x86-64 back end computes every argument into a place of its own first. It then writes
-- the homes one by one if no argument is the old value of another parameter (`xClash`).
--
-- The model does not cover the encoding of the instructions, nor Float values: there every
-- operation rounds on its own, as `loopFloatD` does while cell 264 is not 0.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.GeneralPath

abbrev File := Nat → Nat

def set (m : File) (i v : Nat) : File := fun j => if j = i then v else m j

inductive Expr where
  | const (v : Nat)
  | var (x : Nat)
  | op (f : Nat → Nat → Nat) (a b : Expr)

def Expr.value (env : File) : Expr → Nat
  | .const v => v
  | .var x => env x
  | .op f a b => f (a.value env) (b.value env)

def Expr.vars : Expr → List Nat
  | .const _ => []
  | .var x => [x]
  | .op _ a b => a.vars ++ b.vars

-- 1. Where a variable lives. Registers from `limit` on are homes, those below are temporaries.
inductive Home where
  | reg (r : Nat)
  | slot (s : Nat)

structure State where
  reg : File
  slot : File

def read (s : State) : Home → Nat
  | .reg r => s.reg r
  | .slot k => s.slot k

-- `cgLift`: each variable in a slot stays where `still` finds it, or gets the next register. Its
-- home is that register until `cgUndo`, and the next one lies above it.
def lift (still : State → Nat → Option Nat) : List Nat → Nat → (Nat → Home) → State → Nat × (Nat → Home) × State
  | [], r, h, s => (r, h, s)
  | x :: xs, r, h, s =>
    match h x with
    | .reg _ => lift still xs r h s
    | .slot k =>
      match still s k with
      | some q => lift still xs (max r (q + 1)) (fun y => if y = x then .reg q else h y) s
      | none => lift still xs (r + 1) (fun y => if y = x then .reg r else h y) { s with reg := set s.reg r (s.slot k) }

-- What `slotReg` promises (`scan_sound`): the register holds the slot, and it is one of the first `top`.
def Holds (top : Nat) (still : State → Nat → Option Nat) : Prop :=
  ∀ s k q, still s k = some q → s.reg q = s.slot k ∧ q < top

-- `aB`: the result is in the register of a variable, or in r. The second operand starts
-- above the first one.
def eval (h : Nat → Home) : Expr → Nat → State → Nat × State
  | .const v, r, s => (r, { s with reg := set s.reg r v })
  | .var x, r, s => match h x with
    | .reg q => (q, s)
    | .slot _ => (r, s)
  | .op f a b, r, s =>
    let u := eval h a r s
    let w := eval h b (r + 1) u.2
    (r, { w.2 with reg := set w.2.reg r (f (w.2.reg u.1) (w.2.reg w.1)) })

-- Registers that a tree may need; `loopFull` gives up before `aB` leaves the temporaries.
def Expr.size : Expr → Nat
  | .const _ => 1
  | .var _ => 1
  | .op _ a b => 1 + a.size + b.size

theorem value_congr (env env' : File) (e : Expr) (h : ∀ x ∈ e.vars, env x = env' x) : e.value env = e.value env' := by
  induction e with
  | const v => rfl
  | var x => exact h x (by simp [Expr.vars])
  | op f a b iha ihb =>
    simp only [Expr.vars, List.mem_append] at h
    simp only [Expr.value]
    rw [iha (fun x hx => h x (.inl hx)), ihb (fun x hx => h x (.inr hx))]

-- Every register that is a home is a temporary below r or one that is preserved.
def Fits (limit r : Nat) (h : Nat → Home) : Prop := ∀ x q, h x = .reg q → q < r ∨ limit ≤ q

theorem eval_sound (limit : Nat) (h : Nat → Home) (env : File) (e : Expr) (r : Nat) (s : State)
    (fits : Fits limit r h) (regs : ∀ x ∈ e.vars, ∃ q, h x = .reg q)
    (holds : ∀ x q, h x = .reg q → s.reg q = env x) (room : r + e.size ≤ limit) :
    (eval h e r s).2.reg (eval h e r s).1 = e.value env ∧
    ((eval h e r s).1 ≤ r ∨ limit ≤ (eval h e r s).1) ∧
    (eval h e r s).2.slot = s.slot ∧
    ∀ q, q < r ∨ limit ≤ q → (eval h e r s).2.reg q = s.reg q := by
  induction e generalizing r s with
  | const v =>
    simp only [Expr.size] at room
    refine ⟨by simp [eval, set, Expr.value], .inl (by simp [eval]), rfl, fun q hq => ?_⟩
    simp only [eval, set]; rw [ite_eq_right (by omega)]
  | var x =>
    obtain ⟨q, hq⟩ := regs x (by simp [Expr.vars])
    simp only [eval, hq]
    exact ⟨holds x q hq, (fits x q hq).imp (by omega) id, trivial, fun _ _ => trivial⟩
  | op f a b iha ihb =>
    simp only [Expr.size] at room
    simp only [Expr.vars, List.mem_append] at regs
    obtain ⟨va, pa, sa, ka⟩ := iha r s fits (fun x hx => regs x (.inl hx)) holds (by omega)
    obtain ⟨vb, pb, sb, kb⟩ := ihb (r + 1) (eval h a r s).2
      (fun x q hq => (fits x q hq).imp (by omega) id) (fun x hx => regs x (.inr hx))
      (fun x q hq => by rw [ka q (fits x q hq)]; exact holds x q hq) (by omega)
    refine ⟨?_, .inl (by simp [eval]), by simp only [eval]; rw [sb, sa], fun q hq => ?_⟩
    · simp only [eval, set, Expr.value, ite_true]
      rw [kb _ (pa.imp (by omega) id), va, vb]
    · simp only [eval, set]
      rw [ite_eq_right (by omega), kb q (hq.imp (by omega) id), ka q hq]

theorem lift_sound (limit top : Nat) (still : State → Nat → Option Nat) (ok : Holds top still) (env : File)
    (xs : List Nat) (r : Nat) (h : Nat → Home) (s : State)
    (fits : Fits limit r h) (holds : ∀ x, read s (h x) = env x) (room : max r top + xs.length ≤ limit) :
    let t := lift still xs r h s
    r ≤ t.1 ∧ t.1 ≤ max r top + xs.length ∧ Fits limit t.1 t.2.1 ∧ (∀ x, read t.2.2 (t.2.1 x) = env x) ∧
    (∀ x q, h x = .reg q → t.2.1 x = .reg q) ∧ (∀ x ∈ xs, ∃ q, t.2.1 x = .reg q) ∧
    t.2.2.slot = s.slot ∧ ∀ q, q < r ∨ limit ≤ q → t.2.2.reg q = s.reg q := by
  induction xs generalizing r h s with
  | nil => simp only [lift]; exact ⟨by omega, by simp only [List.length_nil]; omega, fits, holds, fun _ _ e => e, by simp, trivial, fun _ _ => trivial⟩
  | cons x xs ih =>
    simp only [List.length_cons] at room
    cases hx : h x with
    | reg p =>
      obtain ⟨a, b, c, d, e, f, g, k⟩ := ih r h s fits holds (by omega)
      simp only [lift, hx, List.length_cons]
      refine ⟨a, by omega, c, d, e, ?_, g, k⟩
      intro y hy
      rcases List.mem_cons.1 hy with rfl | hy
      · exact ⟨p, e _ _ hx⟩
      · exact f y hy
    | slot j =>
      cases hs : still s j with
      | some p =>
        obtain ⟨same, low⟩ := ok s j p hs
        have fits' : Fits limit (max r (p + 1)) (fun y => if y = x then .reg p else h y) := by
          intro y q hq
          by_cases e : y = x
          · simp [e] at hq; omega
          · simp [e] at hq; exact (fits y q hq).imp (by omega) id
        have holds' : ∀ y, read s (if y = x then .reg p else h y) = env y := by
          intro y
          by_cases e : y = x
          · subst e; have := holds y; rw [hx] at this; simpa [read, same] using this
          · rw [ite_eq_right e]; exact holds y
        obtain ⟨a, b, c, d, e, f, g, k⟩ := ih (max r (p + 1)) _ s fits' holds' (by omega)
        simp only [lift, hx, hs, List.length_cons]
        refine ⟨by omega, by omega, c, d, ?_, ?_, g, fun q hq => k q (hq.imp (by omega) id)⟩
        · intro y q hq
          refine e y q ?_
          rw [ite_eq_right (by intro h'; rw [h', hx] at hq; cases hq)]; exact hq
        · intro y hy
          rcases List.mem_cons.1 hy with rfl | hy
          · exact ⟨p, e _ p (by simp)⟩
          · exact f y hy
      | none =>
        have fits' : Fits limit (r + 1) (fun y => if y = x then .reg r else h y) := by
          intro y q hq
          by_cases e : y = x
          · simp [e] at hq; omega
          · simp [e] at hq; exact (fits y q hq).imp (by omega) id
        have holds' : ∀ y, read { s with reg := set s.reg r (s.slot j) } (if y = x then .reg r else h y) = env y := by
          intro y
          by_cases e : y = x
          · subst e; have := holds y; rw [hx] at this; simpa [read, set] using this
          · rw [ite_eq_right e, ← holds y]
            cases hy : h y with
            | slot _ => rfl
            | reg q => have := fits y q hy; simp only [read, set]; rw [ite_eq_right (by omega)]
        obtain ⟨a, b, c, d, e, f, g, k⟩ := ih (r + 1) _ _ fits' holds' (by omega)
        simp only [lift, hx, hs, List.length_cons]
        refine ⟨by omega, by omega, c, d, ?_, ?_, g, ?_⟩
        · intro y q hq
          refine e y q ?_
          rw [ite_eq_right (by intro h'; rw [h', hx] at hq; cases hq)]; exact hq
        · intro y hy
          rcases List.mem_cons.1 hy with rfl | hy
          · exact ⟨r, e _ r (by simp)⟩
          · exact f y hy
        · intro q hq
          rw [k q (hq.imp (by omega) id)]; simp only [set]; rw [ite_eq_right (by omega)]

-- `cgTry`: the result has the value of the tree, and every home still holds its variable.
theorem tree_sound (limit top : Nat) (still : State → Nat → Option Nat) (ok : Holds top still) (env : File)
    (e : Expr) (r : Nat) (h : Nat → Home) (s : State)
    (homes : ∀ x q, h x = .reg q → limit ≤ q) (holds : ∀ x, read s (h x) = env x)
    (room : max r top + e.vars.length + e.size ≤ limit) :
    let t := lift still e.vars r h s
    let u := eval t.2.1 e t.1 t.2.2
    u.2.reg u.1 = e.value env ∧ ∀ x, read u.2 (h x) = env x := by
  obtain ⟨a, b, c, d, _, f, g, k⟩ := lift_sound limit top still ok env e.vars r h s
    (fun x q hq => .inr (homes x q hq)) holds (by omega)
  obtain ⟨v, _, sl, kp⟩ := eval_sound limit (lift still e.vars r h s).2.1 env e (lift still e.vars r h s).1
    (lift still e.vars r h s).2.2 c f (fun x q hq => by have := d x; rw [hq] at this; exact this) (by omega)
  refine ⟨v, fun x => ?_⟩
  rw [← holds x]
  cases hx : h x with
  | slot j => simp only [read]; rw [sl, g]
  | reg q => simp only [read]; rw [kp q (.inr (homes x q hx)), k q (.inr (homes x q hx))]

-- 2. An instruction writes one register. The last one computes b, and then d takes the value of b.
structure Instr where
  dst : Nat
  val : File → Nat

def step (m : File) (i : Instr) : File := set m i.dst (i.val m)
def runAll (l : List Instr) (m : File) : File := l.foldl step m
def move (d b : Nat) : Instr := { dst := d, val := fun m => m b }

theorem finish_sound (pre : List Instr) (last : Instr) (d : Nat) (m : File) :
    ∀ q, q ≠ last.dst ∨ q = d → runAll (pre ++ [{ last with dst := d }]) m q = runAll (pre ++ [last, move d last.dst]) m q := by
  intro q hq
  simp only [runAll, List.foldl_append, List.foldl_cons, List.foldl_nil, step, move, set]
  by_cases e : q = d
  · simp [e]
  · have : q ≠ last.dst := by exact hq.resolve_right e
    simp [e, this]

-- 3. An operand is a variable or constant, or work that may change memory.
inductive Operand (Mem : Type) where
  | fixed (v : Nat)
  | work (run : Mem → Nat × Mem) (calls : Bool)

variable {Mem : Type}

def inOrder : List (Operand Mem) → Mem → List Nat × Mem
  | [], m => ([], m)
  | .fixed v :: l, m => (v :: (inOrder l m).1, (inOrder l m).2)
  | .work f _ :: l, m => ((f m).1 :: (inOrder l (f m).2).1, (inOrder l (f m).2).2)

def Operand.quiet : Operand Mem → Bool
  | .fixed _ => true
  | .work _ calls => !calls

-- `cgSpill`; `List.all quiet` is `cgAll`. Returns the operands that are left and the memory.
def spill : List (Operand Mem) → Mem → List (Operand Mem) × Mem
  | [], m => ([], m)
  | .fixed v :: l, m => (.fixed v :: (spill l m).1, (spill l m).2)
  | .work f c :: l, m =>
    if (Operand.work f c :: l).all Operand.quiet then (.work f c :: (spill l m).1, (spill l m).2)
    else (.fixed (f m).1 :: (spill l (f m).2).1, (spill l (f m).2).2)

theorem spill_quiet (l : List (Operand Mem)) (m : Mem) (h : l.all Operand.quiet = true) : spill l m = (l, m) := by
  induction l with
  | nil => rfl
  | cons o l ih =>
    have t : l.all Operand.quiet = true := by simp only [List.all_cons, Bool.and_eq_true] at h; exact h.2
    cases o with
    | fixed v => simp only [spill, ih t]
    | work f c => simp only [spill, h, ite_true, ih t]

-- The values and the memory are those of the order from left to right, and no call is left.
theorem spill_sound (l : List (Operand Mem)) (m : Mem) :
    inOrder (spill l m).1 (spill l m).2 = inOrder l m ∧ (spill l m).1.all Operand.quiet = true := by
  induction l generalizing m with
  | nil => exact ⟨rfl, rfl⟩
  | cons o l ih =>
    cases o with
    | fixed v => obtain ⟨a, b⟩ := ih m; exact ⟨by simp only [spill, inOrder, a], by simp [spill, Operand.quiet, b]⟩
    | work f c =>
      by_cases h : (Operand.work f c :: l).all Operand.quiet = true
      · rw [spill_quiet _ m h]; exact ⟨rfl, h⟩
      · obtain ⟨a, b⟩ := ih (f m).2
        exact ⟨by simp only [spill, h, inOrder, a, Bool.false_eq_true, ite_false], by simp [spill, h, Operand.quiet, b]⟩

-- 4. `cgTail`: homes and arguments. `code e` is what the compiler makes of the argument e, and
-- `seen e` the homes that `cgReads` finds in it.
def tail (seen : Expr → List Nat) (code : Expr → Expr) : List (Nat × Expr) → File → File
  | [], m => m
  | (h, e) :: l, m =>
    if l.any (fun a => (seen a.2).contains h) then set (tail seen code l m) h ((code e).value m)
    else tail seen code l (set m h ((code e).value m))

-- The assumption about the source: `cgReads` leaves out no home that the code of an argument reads.
def Complete (seen : Expr → List Nat) (code : Expr → Expr) : Prop := ∀ e, ∀ x ∈ (code e).vars, x ∈ seen e

theorem tail_other (seen : Expr → List Nat) (code : Expr → Expr) (l : List (Nat × Expr)) (m : File) (x : Nat)
    (h : x ∉ l.map Prod.fst) : tail seen code l m x = m x := by
  induction l generalizing m with
  | nil => rfl
  | cons a l ih =>
    simp only [List.map_cons, List.mem_cons, not_or] at h
    simp only [tail]
    split
    · simp only [set]; rw [ite_eq_right h.1]; exact ih m h.2
    · rw [ih _ h.2]; simp only [set]; rw [ite_eq_right h.1]

theorem tail_sound (seen : Expr → List Nat) (code : Expr → Expr) (complete : Complete seen code)
    (l : List (Nat × Expr)) (m : File) (distinct : (l.map Prod.fst).Nodup) :
    ∀ a ∈ l, tail seen code l m a.1 = (code a.2).value m := by
  induction l generalizing m with
  | nil => intro a h; simp at h
  | cons b l ih =>
    simp only [List.map_cons, List.nodup_cons] at distinct
    intro a ha
    simp only [tail]
    split
    · rcases List.mem_cons.1 ha with rfl | ha
      · simp [set]
      · have : a.1 ≠ b.1 := fun e => distinct.1 (e ▸ List.mem_map_of_mem ha)
        simp only [set]; rw [ite_eq_right this]; exact ih m distinct.2 a ha
    · rename_i free
      rcases List.mem_cons.1 ha with rfl | ha
      · rw [tail_other _ _ _ _ _ distinct.1]; simp [set]
      · rw [ih _ distinct.2 a ha]
        refine value_congr _ _ _ (fun x hx => ?_)
        have : x ≠ b.1 := by
          intro e; subst e
          exact free (List.any_eq_true.2 ⟨a, ha, by simpa using complete a.2 _ hx⟩)
        simp only [set]; rw [ite_eq_right this]

-- `cgArg` assigns a distinct place to each waiting value. Slot indices here are byte
-- offsets. `Cj` takes the largest argument count in the program, at least this arity.
def cgArg (i : Nat) : Home := if i < 8 then .reg i else .slot (i * 8 - 64)
def outgoing (n : Nat) : Nat := if n > 12 then (n - 8) * 8 else 32

theorem cgArg_layout (i arity n : Nat) (index : i < arity) (small : arity ≤ 16) (bound : arity ≤ n) :
    (i < 8 ∧ cgArg i = .reg i) ∨
    (8 ≤ i ∧ i ≤ 15 ∧ cgArg i = .slot (i * 8 - 64) ∧ i * 8 - 64 + 8 ≤ outgoing n) := by
  by_cases h : i < 8
  · exact .inl ⟨h, by simp [cgArg, h]⟩
  · refine .inr ⟨by omega, by omega, by simp [cgArg, h], ?_⟩
    unfold outgoing
    split <;> omega

-- Parameter homes remain in the logical file `m` of `tail`. A separate state models
-- argument registers, scratch registers and outgoing slots. This relies on `cgSt`
-- placing homes beyond the outgoing area or in preserved registers, and on `spill_sound`
-- leaving no call that can reuse the argument places. A later expression can overwrite
-- scratch registers arbitrarily, as can the slot-to-slot move via x9 on the way back.
def scratch (s : State) (values : File) : State :=
  { s with reg := fun r => if 8 ≤ r ∧ r < 19 then values r else s.reg r }

def stage (s : State) (h : Home) (v : Nat) : State :=
  match h with
  | .reg r => { s with reg := set s.reg r v }
  | .slot k => { s with slot := set s.slot k v }

theorem scratch_preserves (s : State) (values : File) (i : Nat) :
    read (scratch s values) (cgArg i) = read s (cgArg i) := by
  unfold cgArg
  split <;> simp only [read, scratch] <;> split <;> omega

theorem stage_read (s : State) (v i j : Nat) :
    read (stage s (cgArg i) v) (cgArg j) = if j = i then v else read s (cgArg j) := by
  unfold cgArg
  split <;> split <;> simp only [stage, read, set]
  · rw [ite_eq_right (by omega)]
  · rw [ite_eq_right (by omega)]
  · have same : j * 8 - 64 = i * 8 - 64 ↔ j = i := by omega
    simp only [same]

-- The same left-to-right decisions as `tail`, now saving and reloading each delayed
-- argument in the actual place chosen for its index. `clobber` supplies arbitrary
-- scratch results from argument evaluation and, separately, from a final move.
def staged (place : Nat → Home) (seen : Expr → List Nat) (code : Expr → Expr)
    (clobber : Nat → Bool → File) : Nat → List (Nat × Expr) → File → State → File × State
  | _, [], m, s => (m, s)
  | i, (h, e) :: l, m, s =>
    let t := scratch s (clobber i false)
    let v := (code e).value m
    if l.any (fun a => (seen a.2).contains h) then
      let rest := staged place seen code clobber (i + 1) l m (stage t (place i) v)
      (set rest.1 h (read rest.2 (place i)), scratch rest.2 (clobber i true))
    else staged place seen code clobber (i + 1) l (set m h v) t

theorem staged_refines (seen : Expr → List Nat) (code : Expr → Expr) (clobber : Nat → Bool → File)
    (i : Nat) (l : List (Nat × Expr)) (m : File) (s : State) :
    let result := staged cgArg seen code clobber i l m s
    result.1 = tail seen code l m ∧ ∀ j < i, read result.2 (cgArg j) = read s (cgArg j) := by
  induction l generalizing i m s with
  | nil => exact ⟨rfl, fun _ _ => rfl⟩
  | cons a l ih =>
    simp only [staged, tail]
    split
    · obtain ⟨same, keep⟩ := ih (i + 1) m (stage (scratch s (clobber i false)) (cgArg i) ((code a.2).value m))
      constructor
      · rw [same, keep i (by omega), stage_read, ite_eq_left rfl]
      · intro j hj
        rw [scratch_preserves, keep j (by omega), stage_read, ite_eq_right (by omega), scratch_preserves]
    · obtain ⟨same, keep⟩ := ih (i + 1) (set m a.1 ((code a.2).value m)) (scratch s (clobber i false))
      refine ⟨same, fun j hj => ?_⟩
      rw [keep j (by omega), scratch_preserves]

theorem staged_sound (seen : Expr → List Nat) (code : Expr → Expr) (complete : Complete seen code)
    (clobber : Nat → Bool → File) (l : List (Nat × Expr)) (m : File) (s : State)
    (distinct : (l.map Prod.fst).Nodup) :
    ∀ a ∈ l, (staged cgArg seen code clobber 0 l m s).1 a.1 = (code a.2).value m := by
  rw [(staged_refines seen code clobber 0 l m s).1]
  exact tail_sound seen code complete l m distinct

-- Suffix at the ninth argument. Its new value 42 must wait until the next argument
-- has read the old home. Computing that argument leaves 9 in x8, losing 42 if the
-- index is used as a register number instead of going through `cgArg`.
theorem tail_scratch_counterexample :
    let args : List (Nat × Expr) := [(0, .const 42), (1, .op (· + ·) (.var 0) (.const 1))]
    let m : File := fun _ => 8
    let s : State := ⟨fun _ => 0, fun _ => 0⟩
    let clobber := fun (i : Nat) (_ : Bool) (r : Nat) => if i = 9 ∧ r = 8 then 9 else 0
    (staged Home.reg Expr.vars id clobber 8 args m s).1 0 ≠ 42 ∧
    (staged cgArg Expr.vars id clobber 8 args m s).1 0 = 42 := by decide

-- The code may compute a variable t again from the let that made it, where `pick` says so, and
-- then reads the variables of the let. Those have not changed since: `Fresh`.
def fold (lets : Nat → Option Expr) (pick : Nat → Bool) : Expr → Expr
  | .const v => .const v
  | .var x => if pick x then (lets x).getD (.var x) else .var x
  | .op f a b => .op f (fold lets pick a) (fold lets pick b)

-- `cgReads`: a variable, and the variables of the let behind it.
def reads (lets : Nat → Option Expr) : Expr → List Nat
  | .const _ => []
  | .var x => x :: ((lets x).map Expr.vars).getD []
  | .op _ a b => reads lets a ++ reads lets b

def Fresh (lets : Nat → Option Expr) (m : File) : Prop := ∀ x e, lets x = some e → m x = e.value m

theorem reads_complete (lets : Nat → Option Expr) (pick : Nat → Bool) : Complete (reads lets) (fold lets pick) := by
  intro e
  induction e with
  | const v => intro x h; simp [fold, Expr.vars] at h
  | var y =>
    intro x h
    simp only [fold] at h
    split at h
    · cases found : lets y with
      | none => simpa [reads, found, Expr.vars] using h
      | some d => simp only [found, Option.getD_some] at h; simp [reads, found, h]
    · simp only [Expr.vars, List.mem_singleton] at h; simp [reads, h]
  | op f a b ha hb =>
    intro x h
    simp only [fold, Expr.vars, List.mem_append] at h
    simp only [reads, List.mem_append]
    exact h.imp (ha x) (hb x)

theorem fold_value (lets : Nat → Option Expr) (pick : Nat → Bool) (m : File) (fresh : Fresh lets m) (e : Expr) :
    (fold lets pick e).value m = e.value m := by
  induction e with
  | const v => rfl
  | var x =>
    simp only [fold]
    split
    · cases found : lets x with
      | none => rfl
      | some d => simpa [Expr.value] using (fresh x d found).symm
    · rfl
  | op f a b ha hb => simp only [fold, Expr.value, ha, hb]

-- Each parameter of the next round gets the value its argument has in this round.
theorem tail_fold_sound (lets : Nat → Option Expr) (pick : Nat → Bool) (l : List (Nat × Expr)) (m : File)
    (fresh : Fresh lets m) (distinct : (l.map Prod.fst).Nodup) :
    ∀ a ∈ l, tail (reads lets) (fold lets pick) l m a.1 = a.2.value m := by
  intro a ha
  rw [tail_sound _ _ (reads_complete lets pick) l m distinct a ha, fold_value lets pick m fresh]

-- x86-64, `xRebind`: homes and the places of the new values, from the last to the first.
def rebind : List (Nat × Nat) → File → File
  | [], m => m
  | (h, s) :: l, m => set (rebind l m) h (rebind l m s)

theorem rebind_other (l : List (Nat × Nat)) (m : File) (x : Nat) (h : x ∉ l.map Prod.fst) : rebind l m x = m x := by
  induction l with
  | nil => rfl
  | cons a l ih =>
    simp only [List.map_cons, List.mem_cons, not_or] at h
    simp only [rebind, set]; rw [ite_eq_right h.1]; exact ih h.2

theorem rebind_sound (l : List (Nat × Nat)) (m : File) (distinct : (l.map Prod.fst).Nodup)
    (clash : ∀ a ∈ l, a.2 = a.1 ∨ a.2 ∉ l.map Prod.fst) : ∀ a ∈ l, rebind l m a.1 = m a.2 := by
  induction l with
  | nil => intro a h; simp at h
  | cons b l ih =>
    simp only [List.map_cons, List.nodup_cons, List.mem_cons, not_or] at distinct clash
    intro a ha
    simp only [rebind, set]
    rcases List.mem_cons.1 ha with rfl | ha
    · rw [ite_eq_left rfl]
      rcases clash a (.inl rfl) with e | e
      · rw [e]; exact rebind_other _ _ _ distinct.1
      · exact rebind_other _ _ _ e.2
    · have : a.1 ≠ b.1 := fun e => distinct.1 (e ▸ List.mem_map_of_mem ha)
      rw [ite_eq_right this]
      exact ih distinct.2 (fun a ha => (clash a (.inr ha)).imp id And.right) a ha

-- x8 is loaded with one variable, and the evaluator begins at x8 too.
theorem lift_overlap_counterexample :
    ∃ (e : Expr) (h : Nat → Home) (s : State), let t := lift (fun _ _ => none) e.vars 8 h s
      let u := eval t.2.1 e 8 t.2.2
      u.2.reg u.1 ≠ e.value s.slot :=
  ⟨.op (· - ·) (.op (· + ·) (.var 0) (.const 1)) (.var 0), .slot, { reg := fun _ => 0, slot := fun _ => 7 }, by decide⟩

-- The variable stays in x9, and the next register is x9 as well.
theorem lift_in_place_counterexample :
    ∃ (e : Expr) (h : Nat → Home) (s : State), s.reg 9 = s.slot 0 ∧ h 0 = .reg 9 ∧
      let u := eval h e 9 s
      u.2.reg u.1 ≠ e.value s.slot :=
  ⟨.op (· - ·) (.op (· + ·) (.var 0) (.const 1)) (.var 0), fun _ => .reg 9, { reg := fun _ => 7, slot := fun _ => 7 }, rfl, rfl, by decide⟩

-- Both arms of an `if` leave their value in x8, and the first one jumps behind the last
-- instruction of the second one. That instruction now writes x0, so the first value is lost.
theorem finish_branch_counterexample :
    ∃ (first : Bool) (m : File), let one : Instr := ⟨8, fun _ => 1⟩
      let two : Instr := ⟨8, fun _ => 2⟩
      (if first then runAll [one] m else runAll [{ two with dst := 0 }] m) 0
        ≠ runAll [move 0 8] (if first then runAll [one] m else runAll [two] m) 0 :=
  ⟨true, fun _ => 0, by decide⟩

-- Somebody still expects the value in the temporary.
theorem finish_record_counterexample :
    ∃ (m : File), let last : Instr := ⟨8, fun _ => 1⟩
      runAll [{ last with dst := 0 }] m 8 ≠ runAll [last, move 0 8] m 8 :=
  ⟨fun _ => 0, by decide⟩

-- f(load(p), store(p)) where only the operand itself is asked for calls: the load comes last.
theorem spill_order_counterexample :
    ∃ (load store : Operand Nat) (m : Nat), load.quiet = true ∧ store.quiet = false ∧
      (inOrder [load] (inOrder [store] m).2).1 ≠ (inOrder [load, store] m).1.take 1 :=
  ⟨.work (fun m => (m, m)) false, .work (fun _ => (0, 5)) true, 1, by decide⟩

-- go(y, x) with each argument written to its home at once.
theorem tail_swap_counterexample :
    ∃ (m : File), let one := set m 19 (m 20)
      set one 20 (one 19) 20 ≠ m 19 :=
  ⟨fun x => x, by decide⟩

-- let t := w * 8; go(w + 1, t): w is x21, t is in x26 and the second parameter is x24. The code
-- of the second argument reads x21, but a list of the variables in it has only x26.
theorem tail_unseen_counterexample :
    let lets : Nat → Option Expr := fun x => if x = 26 then some (.op (· * ·) (.var 21) (.const 8)) else none
    let code := fold lets (fun _ => true)
    ∃ (m : File), Fresh lets m ∧ ¬Complete Expr.vars code ∧
      tail Expr.vars code [(21, .op (· + ·) (.var 21) (.const 1)), (24, .var 26)] m 24 ≠ m 26 := by
  refine ⟨fun x => if x = 26 then 40 else 5, ?_, ?_, by decide⟩
  · intro x e h
    by_cases hx : x = 26
    · subst hx; simp only [ite_true, Option.some.injEq] at h; subst h; decide
    · simp [hx] at h
  · intro h
    have := h (.var 26) 21 (by decide)
    simp [Expr.vars] at this

theorem rebind_clash_counterexample :
    ∃ (m : File), rebind [(1, 2), (2, 1)] m 1 ≠ m 2 :=
  ⟨fun x => x, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``value_congr, ``eval_sound, ``lift_sound, ``tree_sound, ``finish_sound, ``spill_quiet, ``spill_sound,
    ``tail_other, ``tail_sound, ``cgArg_layout, ``scratch_preserves, ``stage_read, ``staged_refines, ``staged_sound,
    ``tail_scratch_counterexample, ``reads_complete, ``fold_value, ``tail_fold_sound, ``rebind_other, ``rebind_sound, ``lift_overlap_counterexample, ``lift_in_place_counterexample,
    ``finish_branch_counterexample,
    ``finish_record_counterexample, ``spill_order_counterexample, ``tail_swap_counterexample,
    ``tail_unseen_counterexample, ``rebind_clash_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.GeneralPath: audited {thms.length} theorems"

run_cmd auditAll

end Fire.GeneralPath
