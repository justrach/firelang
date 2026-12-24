import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level soundness of a call in an arm of a register loop: `loopCall` in
-- bootstrap/loop.fire (ARM64) and `xlCall` in bootstrap/xloop.fire (x86-64).
--
-- Such a loop keeps its variables in registers that a callee may change. The
-- invariant: when the arm ends, every register that is still in use holds what it held
-- before the call, the result is in its own register, and each cached fact that is kept
-- names a register of the first kind. In use are
--   x0 .. x(n-1)   parameters and slice pointers (cell 262)
--   x8 .. x(r-1)   temporaries; r receives the result
--   x16 and x17    if they hold a parked product (cells 226 and 190)
--   x19 .. x28     which the callee preserves
-- The flags and the Float registers are not on the list. No call may come between a
-- comparison and the code that reads its flags: `lCc` joins two comparisons only if the
-- second one reads variables and literals. A call is refused while a Float register is
-- in use (cell 229 and `lFt`); the constant in d4 is loaded again after the call.
--
-- Registers are numbered 0..30 for x0..x30, 31 for the flags and 32.. for d0.. . The model does
-- not cover the encoding of the instructions, nor the callee's use of its own frame.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopCall

abbrev File := Nat → Nat

def set (m : File) (i v : Nat) : File := fun j => if j = i then v else m j

structure State where
  reg : File
  slot : File

-- The save area: x30 at sp, xN at sp + 16 + 8 * N.
def addr (x : Nat) : Nat := if x = 30 then 0 else 16 + 8 * x

theorem addr_injective {x y : Nat} (h : addr x = addr y) : x = y := by
  unfold addr at h; split at h <;> split at h <;> omega

-- STP and LDP need pairs that lie next to each other, inside the 160 bytes.
theorem addr_pair (j : Nat) (h : j < 9) :
    addr (2 * j + 1) = addr (2 * j) + 8 ∧ addr (2 * j) % 16 = 0 ∧ addr (2 * j + 1) + 8 ≤ 160 := by
  unfold addr; split <;> split <;> omega

def store (at_ : Nat → Nat) (s : State) (x : Nat) : State := { s with slot := set s.slot (at_ x) (s.reg x) }
def load (at_ : Nat → Nat) (s : State) (x : Nat) : State := { s with reg := set s.reg x (s.slot (at_ x)) }

-- `lCv` saves whole pairs.
def saved (n r : Nat) (parked : Bool) (x : Nat) : Bool :=
  let i := x / 2 * 2
  decide (i < n) || (decide (7 < i) && decide (i < r)) || (decide (i = 16) && parked)

def pairs (n r : Nat) (parked : Bool) : List Nat := (List.range 18).filter (saved n r parked)

-- `lCm`: the arguments go to x0, x1, ... in order. A source below the target has been
-- overwritten by then and is read from its save slot.
def moves : List Nat → Nat → State → State
  | [], _, s => s
  | v :: vs, k, s => moves vs (k + 1) { s with reg := set s.reg k (if v < k then s.slot (addr v) else s.reg v) }

-- What a callee may do: anything, except to x19 .. x28.
structure Callee where
  out : File → File
  keeps : ∀ m x, 19 ≤ x → x ≤ 28 → out m x = m x

-- An odd r shares a pair that is loaded again, so its result goes to the slot.
def result (r : Nat) (s : State) : State :=
  if r % 2 = 1 ∧ r < 18 then { s with slot := set s.slot (addr r) (s.reg 0) }
  else { s with reg := set s.reg r (s.reg 0) }

def entry (n r : Nat) (parked : Bool) (args : List Nat) (s : State) : State :=
  moves args 0 ((30 :: pairs n r parked).foldl (store addr) s)

def call (c : Callee) (n r : Nat) (parked : Bool) (args : List Nat) (s : State) : State :=
  let s := entry n r parked args s
  (30 :: pairs n r parked).foldl (load addr) (result r { s with reg := c.out s.reg })

def Live (n r : Nat) (parked : Bool) (x : Nat) : Prop :=
  x < n ∨ (8 ≤ x ∧ x < r ∧ x < 18) ∨ ((x = 16 ∨ x = 17) ∧ parked = true) ∨ (19 ≤ x ∧ x ≤ 28) ∨ x = 30

theorem stores_reg (at_ : Nat → Nat) (l : List Nat) (s : State) : (l.foldl (store at_) s).reg = s.reg := by
  induction l generalizing s with
  | nil => rfl
  | cons x l ih => simp only [List.foldl_cons, ih, store]

theorem stores_slot (l : List Nat) (s : State) (x : Nat) :
    (l.foldl (store addr) s).slot (addr x) = if x ∈ l then s.reg x else s.slot (addr x) := by
  induction l generalizing s with
  | nil => simp
  | cons y l ih =>
    simp only [List.foldl_cons, ih, List.mem_cons]
    by_cases h : x ∈ l
    · simp [h, store]
    · by_cases e : x = y
      · subst e; simp [h, store, set]
      · have : addr x ≠ addr y := fun a => e (addr_injective a)
        simp [h, e, store, set, this]

theorem loads_slot (l : List Nat) (s : State) : (l.foldl (load addr) s).slot = s.slot := by
  induction l generalizing s with
  | nil => rfl
  | cons x l ih => simp only [List.foldl_cons, ih, load]

theorem loads_reg (l : List Nat) (s : State) (x : Nat) :
    (l.foldl (load addr) s).reg x = if x ∈ l then s.slot (addr x) else s.reg x := by
  induction l generalizing s with
  | nil => simp
  | cons y l ih =>
    simp only [List.foldl_cons, ih, List.mem_cons]
    by_cases h : x ∈ l
    · simp [h, load]
    · by_cases e : x = y
      · subst e; simp [h, load, set]
      · simp [h, e, load, set]

theorem moves_slot (vs : List Nat) (k : Nat) (s : State) : (moves vs k s).slot = s.slot := by
  induction vs generalizing k s with
  | nil => rfl
  | cons v vs ih => simp only [moves, ih]

theorem moves_other (vs : List Nat) (k : Nat) (s : State) (x : Nat) (h : x < k ∨ k + vs.length ≤ x) :
    (moves vs k s).reg x = s.reg x := by
  induction vs generalizing k s with
  | nil => rfl
  | cons v vs ih =>
    simp only [List.length_cons] at h
    simp only [moves]
    rw [ih (k + 1) _ (by omega)]
    simp only [set]
    rw [ite_eq_right (by omega)]

-- Every argument register gets what its source held before the first move.
theorem moves_sound (old : File) (vs : List Nat) (k : Nat) (s : State)
    (above : ∀ x, k ≤ x → s.reg x = old x)
    (kept : ∀ v ∈ vs, v < k + vs.length → s.slot (addr v) = old v) :
    ∀ j v, vs[j]? = some v → (moves vs k s).reg (k + j) = old v := by
  induction vs generalizing k s with
  | nil => intro j v h; simp at h
  | cons w vs ih =>
    intro j v h
    simp only [moves]
    cases j with
    | zero =>
      simp only [List.getElem?_cons_zero, Option.some.injEq] at h
      subst h
      rw [moves_other _ _ _ _ (by omega)]
      simp only [Nat.add_zero, set, ite_true]
      split
      · exact kept _ (by simp) (by simp only [List.length_cons]; omega)
      · exact above _ (by omega)
    | succ j =>
      simp only [List.getElem?_cons_succ] at h
      have := ih (k + 1) { s with reg := set s.reg k (if w < k then s.slot (addr w) else s.reg w) }
        (fun x hx => by simp only [set]; rw [ite_eq_right (by omega)]; exact above x (by omega))
        (fun v hv hl => kept v (by simp [hv]) (by simp only [List.length_cons]; omega)) j v h
      rw [← this]; congr 1; omega

theorem mem_pairs {n r : Nat} {parked : Bool} {x : Nat} :
    x ∈ pairs n r parked ↔ x < 18 ∧ saved n r parked x = true := by
  simp [pairs, List.mem_filter, List.mem_range]

theorem live_saved {n r : Nat} {parked : Bool} {x : Nat} (h : Live n r parked x)
    (low : x < 18) : x ∈ pairs n r parked := by
  refine mem_pairs.2 ⟨low, ?_⟩
  simp only [saved, Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq]
  rcases h with h | h | h | h | h
  · omega
  · omega
  · exact .inr ⟨by omega, h.2⟩
  · omega
  · omega

-- An even r is not loaded again, provided no product is parked in it.
theorem even_result_free {n r : Nat} {parked : Bool} (_ : n ≤ 8) (h8 : 8 ≤ r)
    (free : parked = true → r ≠ 16) (even : ¬(r % 2 = 1 ∧ r < 18)) : r ∉ pairs n r parked := by
  intro h
  obtain ⟨low, h⟩ := mem_pairs.1 h
  simp only [saved, Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq] at h
  rcases h with (h | h) | h
  · exact absurd h (by omega)
  · omega
  · exact free h.2 (by omega)

-- The callee gets its arguments, the result arrives in r, and every register in use
-- keeps its value. `free` holds because `aZ` skips x16 and x17 in a loop that parks products.
theorem call_sound (c : Callee) (n r : Nat) (parked : Bool) (args : List Nat) (s : State)
    (hn : n ≤ 8) (h8 : 8 ≤ r) (h30 : r ≤ 28) (len : args.length ≤ 8)
    (free : parked = true → r ≠ 16) (src : ∀ v ∈ args, v < n ∨ 8 ≤ v) :
    (∀ j v, args[j]? = some v → (entry n r parked args s).reg j = s.reg v) ∧
    (call c n r parked args s).reg r = c.out (entry n r parked args s).reg 0 ∧
    ∀ x, Live n r parked x → x ≠ r → (call c n r parked args s).reg x = s.reg x := by
  have slots : ∀ x, x ∈ 30 :: pairs n r parked → (entry n r parked args s).slot (addr x) = s.reg x := by
    intro x hx
    simp only [entry, moves_slot, stores_slot, hx, ite_true]
  refine ⟨?_, ?_, ?_⟩
  · intro j v h
    have := moves_sound s.reg args 0 ((30 :: pairs n r parked).foldl (store addr) s)
      (fun x _ => by rw [stores_reg])
      (fun v hv hl => by
        rw [stores_slot, ite_eq_left]
        have : v < n := by have := src v hv; omega
        exact List.mem_cons_of_mem _ (live_saved (.inl this) (by omega))) j v h
    simpa [entry] using this
  · simp only [call, loads_reg, result]
    by_cases odd : r % 2 = 1 ∧ r < 18
    · have : r ∈ 30 :: pairs n r parked := by
        refine List.mem_cons_of_mem _ (mem_pairs.2 ⟨odd.2, ?_⟩)
        simp only [saved, Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq]; omega
      simp [this, odd, set]
    · have : r ∉ 30 :: pairs n r parked := by
        simp only [List.mem_cons, not_or]
        exact ⟨by omega, even_result_free hn h8 free odd⟩
      simp [this, odd, set]
  · intro x live ne
    simp only [call, loads_reg]
    by_cases h : x ∈ 30 :: pairs n r parked
    · rw [ite_eq_left h, ← slots x h]
      simp only [result]
      split
      · have : addr x ≠ addr r := fun a => ne (addr_injective a)
        simp [set, this]
      · rfl
    · have high : 19 ≤ x ∧ x ≤ 28 := by
        simp only [List.mem_cons, not_or] at h
        by_cases low : x < 18
        · exact absurd (live_saved live low) h.2
        · rcases live with l | l | l | l | l <;> omega
      rw [ite_eq_right h]
      have : (result r { entry n r parked args s with reg := c.out (entry n r parked args s).reg }).reg x
          = c.out (entry n r parked args s).reg x := by
        simp only [result]; split
        · rfl
        · simp [set, ne]
      rw [this, c.keeps _ _ high.1 high.2]
      simp only [entry]
      rw [moves_other _ _ _ _ (by omega), stores_reg]

-- A fact: this register holds this value. `loopRestCse` and `lMt` bring the facts from
-- before the `if` back at its end, so they must hold in both arms.
def Holds (facts : List (Nat × Nat)) (m : File) : Prop := ∀ f ∈ facts, m f.1 = f.2

theorem join_sound (c : Callee) (n r : Nat) (parked taken : Bool) (args : List Nat) (s : State)
    (facts : List (Nat × Nat)) (hn : n ≤ 8) (h8 : 8 ≤ r) (h30 : r ≤ 28) (len : args.length ≤ 8)
    (free : parked = true → r ≠ 16) (src : ∀ v ∈ args, v < n ∨ 8 ≤ v)
    (before : Holds facts s.reg) (live : ∀ f ∈ facts, Live n r parked f.1 ∧ f.1 ≠ r) (other : Nat) :
    Holds facts (if taken then (call c n r parked args s).reg else set s.reg r other) := by
  intro f hf
  obtain ⟨l, ne⟩ := live f hf
  cases taken with
  | true => simp only [ite_true]; rw [(call_sound c n r parked args s hn h8 h30 len free src).2.2 _ l ne]; exact before f hf
  | false => simp [set, ne, before f hf]

-- x86-64. `xlNs` picks the caller-saved registers that are read after the call, `xlSs`
-- pushes them, `xlMv` moves the arguments and `xlLs` loads the literal ones, which read nothing.
structure Machine where
  reg : File
  stack : List Nat

def push (m : Machine) (x : Nat) : Machine := { m with stack := m.reg x :: m.stack }
def pop (m : Machine) (x : Nat) : Machine := { reg := set m.reg x (m.stack.headD 0), stack := m.stack.tail }

-- An argument that is not a literal: the register it has to reach, the one it is in now (E[13]),
-- and the value it had before the first move, which only the proof knows.
structure Arg where
  to : Nat
  at_ : Nat
  val : Nat

def swap (a b x : Nat) : Nat := if x = a then b else if x = b then a else x

def isOpen (a : Arg) : Bool := decide (a.at_ ≠ a.to)

-- One step of `xlMv`: a move whose target no argument reads (`xlAs`), and that argument is
-- there; if there is none, XCHG for an open one, and `xlSw` gives the two registers each
-- other's name in all arguments.
inductive Step : File × List Arg → File × List Arg → Prop
  | move (m : File) (l r : List Arg) (a : Arg) (free : ∀ b ∈ l ++ a :: r, b.at_ ≠ a.to) :
      Step (m, l ++ a :: r) (set m a.to (m a.at_), l ++ { a with at_ := a.to } :: r)
  | xchg (m : File) (args : List Arg) (a : Arg) (mem : a ∈ args) (todo : a.at_ ≠ a.to)
      (stuck : ∀ b ∈ args, b.at_ ≠ b.to → ∃ c ∈ args, c.at_ = b.to) :
      Step (m, args) (fun x => m (swap a.to a.at_ x), args.map fun b => { b with at_ := swap a.to a.at_ b.at_ })

inductive Steps : File × List Arg → File × List Arg → Prop
  | refl (s : File × List Arg) : Steps s s
  | tail {s t u : File × List Arg} : Steps s t → Step t u → Steps s u

-- Every argument is where E[13] says, and the targets are different registers.
def Placed (s : File × List Arg) : Prop :=
  (∀ a ∈ s.2, s.1 a.at_ = a.val) ∧ (s.2.map Arg.to).Nodup

theorem swap_swap (a b x : Nat) : swap a b (swap a b x) = x := by
  unfold swap
  by_cases h : x = a <;> by_cases k : x = b <;> simp_all

theorem step_placed {s t : File × List Arg} (h : Step s t) (p : Placed s) : Placed t := by
  obtain ⟨vals, nodup⟩ := p
  cases h with
  | move m l r a free =>
    refine ⟨fun b hb => ?_, by simpa using nodup⟩
    simp only [List.mem_append, List.mem_cons] at hb
    have other : ∀ b ∈ l ++ a :: r, set m a.to (m a.at_) b.at_ = b.val := fun b hb => by
      simp only [set]; rw [ite_eq_right (free b hb)]; exact vals b hb
    rcases hb with hb | hb | hb
    · exact other b (by simp [hb])
    · subst hb; simp only [set, ite_true]; exact vals a (by simp)
    · exact other b (by simp [hb])
  | xchg m args a mem todo stuck =>
    refine ⟨fun b hb => ?_, by simpa [List.map_map, Function.comp_def] using nodup⟩
    obtain ⟨c, hc, rfl⟩ := List.mem_map.1 hb
    simp only [swap_swap]; exact vals c hc

theorem steps_placed {s t : File × List Arg} (h : Steps s t) (p : Placed s) : Placed t := by
  induction h with
  | refl => exact p
  | tail _ st ih => exact step_placed st ih

-- No two different values in one list of the same length, so the lists have the same members.
theorem nodup_length {l r : List Nat} (d : l.Nodup) (h : ∀ x ∈ l, x ∈ r) : l.length ≤ r.length := by
  induction l generalizing r with
  | nil => simp
  | cons x l ih =>
    have hx := h x (by simp)
    obtain ⟨nx, d⟩ := List.nodup_cons.1 d
    have := ih (r := r.erase x) d (fun y hy => (List.mem_erase_of_ne (fun e => nx (by rw [← e]; exact hy))).2 (h y (by simp [hy])))
    rw [List.length_erase_of_mem hx] at this
    have := List.length_pos_of_mem hx
    simp only [List.length_cons]; omega

theorem covered {l r : List Nat} (d : l.Nodup) (h : ∀ x ∈ l, x ∈ r) (len : r.length ≤ l.length) : ∀ x ∈ r, x ∈ l := by
  intro x hx
  refine Classical.byContradiction fun nx => ?_
  have := nodup_length d (r := r.erase x) (fun y hy => (List.mem_erase_of_ne (fun e => nx (by rw [← e]; exact hy))).2 (h y hy))
  rw [List.length_erase_of_mem hx] at this
  have := List.length_pos_of_mem hx
  omega

theorem target_inj {args : List Arg} (d : (args.map Arg.to).Nodup) {a b : Arg} (ha : a ∈ args) (hb : b ∈ args)
    (e : a.to = b.to) : a = b := by
  induction args with
  | nil => simp at ha
  | cons c args ih =>
    simp only [List.map_cons, List.nodup_cons] at d
    rcases List.mem_cons.1 ha with ha | ha <;> rcases List.mem_cons.1 hb with hb | hb
    · rw [ha, hb]
    · exact absurd (List.mem_map.2 ⟨b, hb, by rw [← e, ha]⟩) d.1
    · exact absurd (List.mem_map.2 ⟨a, ha, by rw [e, hb]⟩) d.1
    · exact ih d.2 ha hb

-- When every open argument is stuck, the registers they are in are the registers they go to.
-- So XCHG writes argument registers only: never one that the callee's caller expects back.
theorem stuck_cycle {args : List Arg} (d : (args.map Arg.to).Nodup)
    (stuck : ∀ b ∈ args, b.at_ ≠ b.to → ∃ c ∈ args, c.at_ = b.to) :
    ∀ a ∈ args, a.at_ ≠ a.to → ∃ b ∈ args, b.at_ ≠ b.to ∧ b.to = a.at_ := by
  intro a ha todo
  have nd : ((args.filter isOpen).map Arg.to).Nodup := d.sublist ((List.filter_sublist).map _)
  have sub : ∀ x ∈ (args.filter isOpen).map Arg.to, x ∈ (args.filter isOpen).map Arg.at_ := by
    intro x hx
    obtain ⟨b, hb, rfl⟩ := List.mem_map.1 hx
    obtain ⟨hb, ob⟩ := List.mem_filter.1 hb
    have ob : b.at_ ≠ b.to := by simpa [isOpen] using ob
    obtain ⟨c, hc, e⟩ := stuck b hb ob
    refine List.mem_map.2 ⟨c, List.mem_filter.2 ⟨hc, ?_⟩, e⟩
    simp only [isOpen, decide_eq_true_eq]
    intro done
    have := target_inj d hc hb (by rw [← done, e])
    subst this; exact ob done
  have := covered nd sub (by simp) a.at_ (List.mem_map.2 ⟨a, List.mem_filter.2 ⟨ha, by simpa [isOpen] using todo⟩, rfl⟩)
  obtain ⟨b, hb, e⟩ := List.mem_map.1 this
  obtain ⟨hb, ob⟩ := List.mem_filter.1 hb
  exact ⟨b, hb, by simpa [isOpen] using ob, e⟩

-- Only argument registers change.
theorem step_other {s t : File × List Arg} (h : Step s t) (p : Placed s) (x : Nat) (hx : ∀ a ∈ s.2, a.to ≠ x) :
    t.1 x = s.1 x ∧ ∀ a ∈ t.2, a.to ≠ x := by
  cases h with
  | move m l r a free =>
    refine ⟨by simp [set, Ne.symm (hx a (by simp))], fun b hb => ?_⟩
    simp only [List.mem_append, List.mem_cons] at hb
    rcases hb with hb | hb | hb
    · exact hx b (by simp [hb])
    · subst hb; exact hx a (by simp)
    · exact hx b (by simp [hb])
  | xchg m args a mem todo stuck =>
    obtain ⟨b, hb, _, e⟩ := stuck_cycle p.2 stuck a mem todo
    have h1 := hx a mem
    have h2 := hx b hb
    refine ⟨by simp only [swap]; rw [ite_eq_right (Ne.symm h1), ite_eq_right (by omega)], fun c hc => ?_⟩
    obtain ⟨b, hb, rfl⟩ := List.mem_map.1 hc
    exact hx b hb

theorem steps_other {s t : File × List Arg} (h : Steps s t) (p : Placed s) (x : Nat) (hx : ∀ a ∈ s.2, a.to ≠ x) :
    t.1 x = s.1 x ∧ ∀ a ∈ t.2, a.to ≠ x := by
  induction h with
  | refl => exact ⟨rfl, hx⟩
  | tail pre st ih =>
    obtain ⟨e, hx⟩ := ih
    obtain ⟨e2, hx2⟩ := step_other st (steps_placed pre p) x hx
    exact ⟨e2.trans e, hx2⟩

def openCount (s : File × List Arg) : Nat := (s.2.filter isOpen).length

theorem filter_length_lt {f g : Arg → Bool} {l : List Arg} (h : ∀ x ∈ l, g x = true → f x = true)
    (a : Arg) (ha : a ∈ l) (fa : f a = true) (ga : g a = false) : (l.filter g).length < (l.filter f).length := by
  induction l with
  | nil => simp at ha
  | cons b l ih =>
    have le : ∀ l : List Arg, (∀ x ∈ l, g x = true → f x = true) → (l.filter g).length ≤ (l.filter f).length := by
      intro l h
      induction l with
      | nil => simp
      | cons c l ih2 =>
        have := ih2 (fun x hx => h x (by simp [hx]))
        have hc := h c (by simp)
        simp only [List.filter_cons]
        cases gc : g c <;> cases fc : f c <;> simp_all <;> omega
    rcases List.mem_cons.1 ha with ha | ha
    · subst ha
      have := le l (fun x hx => h x (by simp [hx]))
      simp only [List.filter_cons, fa, ga, ite_true, List.length_cons, Bool.false_eq_true, ite_false]; omega
    · have := ih (fun x hx => h x (by simp [hx])) ha
      have hb := h b (by simp)
      simp only [List.filter_cons]
      cases gb : g b <;> cases fb : f b <;> simp_all <;> omega

-- Every step closes an argument and opens none, so `xlMv` ends after at most six steps.
theorem step_closes {s t : File × List Arg} (h : Step s t) (p : Placed s) : openCount t < openCount s := by
  cases h with
  | move m l r a free =>
    have : isOpen a = true := by simpa [isOpen] using free a (by simp)
    simp only [openCount, List.filter_append, List.filter_cons, this, List.length_append]
    simp [isOpen]
  | xchg m args a mem td stuck =>
    simp only [openCount, List.filter_map, List.length_map]
    refine filter_length_lt (fun b hb hg => ?_) a mem (by simpa [isOpen] using td) (by simp [isOpen, swap, td])
    simp only [Function.comp, isOpen, decide_eq_true_eq] at hg ⊢
    intro done
    obtain ⟨c, hc, oc, e⟩ := stuck_cycle p.2 stuck a mem td
    have n1 : b.to ≠ a.to := fun e => by have := target_inj p.2 hb mem e; subst this; exact td done
    have n2 : b.to ≠ a.at_ := fun h => by have := target_inj p.2 hb hc (h.trans e.symm); subst this; exact oc done
    exact hg (by rw [done]; simp [swap, n1, n2])

-- One of the two steps is always possible while an argument is open.
theorem step_exists (m : File) (args : List Arg) (a : Arg) (mem : a ∈ args) (todo : a.at_ ≠ a.to) :
    ∃ t, Step (m, args) t := by
  by_cases h : ∃ b ∈ args, b.at_ ≠ b.to ∧ ∀ c ∈ args, c.at_ ≠ b.to
  · obtain ⟨b, hb, _, free⟩ := h
    obtain ⟨l, r, rfl⟩ := List.append_of_mem hb
    exact ⟨_, .move m l r b free⟩
  · refine ⟨_, .xchg m args a mem todo fun b hb ob => ?_⟩
    refine Classical.byContradiction fun n => h ⟨b, hb, ob, fun c hc e => n ⟨c, hc, e⟩⟩

-- At the end every argument register has the value its source had before the first move.
theorem moves_x64_sound {m t : File} {args rest : List Arg} (h : Steps (m, args) (t, rest))
    (vals : ∀ a ∈ args, m a.at_ = a.val) (d : (args.map Arg.to).Nodup) (done : ∀ a ∈ rest, a.at_ = a.to) :
    ∀ a ∈ rest, t a.to = a.val := by
  intro a ha
  have := (steps_placed h ⟨vals, d⟩).1 a ha
  rwa [done a ha] at this

def pushAll (l : List Nat) (m : Machine) : Machine := l.foldl push m
def popAll (l : List Nat) (m : Machine) : Machine := l.foldr (fun x m => pop m x) m

theorem pop_reg (m : Machine) (x : Nat) : (pop m x).reg = set m.reg x (m.stack.headD 0) := rfl
theorem pop_stack (m : Machine) (x : Nat) : (pop m x).stack = m.stack.tail := rfl
theorem push_stack (m : Machine) (x : Nat) : (push m x).stack = m.reg x :: m.stack := rfl

theorem pushAll_reg (l : List Nat) (m : Machine) : (pushAll l m).reg = m.reg := by
  induction l generalizing m with
  | nil => rfl
  | cons x l ih => simp only [pushAll, List.foldl_cons] at *; rw [ih]; rfl

-- What was pushed comes back, whatever happened to the registers in between.
theorem popAll_pushAll (l : List Nat) (m : Machine) (after : File) :
    (popAll l { reg := after, stack := (pushAll l m).stack }).stack = m.stack ∧
    ∀ x, (popAll l { reg := after, stack := (pushAll l m).stack }).reg x = if x ∈ l then m.reg x else after x := by
  induction l generalizing m with
  | nil => exact ⟨rfl, fun x => by simp [popAll]⟩
  | cons y l ih =>
    obtain ⟨st, rg⟩ := ih (push m y)
    simp only [pushAll, popAll, List.foldl_cons, List.foldr_cons] at *
    refine ⟨by rw [pop_stack, st, push_stack, List.tail_cons], fun x => ?_⟩
    rw [pop_reg, st, push_stack, List.headD_cons]
    by_cases e : x = y
    · simp [set, e]
    · simp only [set, e, List.mem_cons, ite_false, false_or]; rw [rg x]; rfl

-- The result goes to r before the POPs; r is not among the saved ones (`r!=k` in `xlNd`).
def callX64 (out : File → File) (l : List Nat) (r : Nat) (entry : File) (m : Machine) : Machine :=
  popAll l { reg := set (out entry) r (out entry 0), stack := (pushAll l m).stack }

-- `entry` is the register file at the CALL, after the moves. A register that is read later
-- is one that was pushed, or one that the callee gives back and no argument goes to.
theorem callX64_sound (out : File → File) (kept : Nat → Prop) (keeps : ∀ m x, kept x → out m x = m x)
    (l : List Nat) (r : Nat) (args rest : List Arg) (m : Machine) (entry : File)
    (moves : Steps (m.reg, args) (entry, rest)) (vals : ∀ a ∈ args, m.reg a.at_ = a.val) (d : (args.map Arg.to).Nodup)
    (result : r ∉ l) (live : Nat → Prop) (saved : ∀ x, live x → x ≠ r → x ∈ l ∨ (kept x ∧ ∀ a ∈ args, a.to ≠ x)) :
    (callX64 out l r entry m).stack = m.stack ∧
    (callX64 out l r entry m).reg r = out entry 0 ∧
    ∀ x, live x → x ≠ r → (callX64 out l r entry m).reg x = m.reg x := by
  have p := popAll_pushAll l m (set (out entry) r (out entry 0))
  refine ⟨p.1, ?_, fun x hx ne => ?_⟩
  · simp only [callX64]; rw [p.2 r, ite_eq_right result]; simp [set]
  · simp only [callX64]; rw [p.2 x]
    by_cases h : x ∈ l
    · rw [ite_eq_left h]
    · rw [ite_eq_right h]
      obtain ⟨k, away⟩ := (saved x hx ne).resolve_left h
      simp only [set, ne, ite_false]
      rw [keeps _ _ k]
      exact (steps_other moves ⟨vals, d⟩ x away).1

-- RSP is 8 past a multiple of 16 when a function starts. The prologue pushes p registers
-- (cell 289), the call saves q, and one more slot is added when p + q is even.
def slots (p q : Nat) : Nat := p + q + (if (p + q) % 2 = 0 then 1 else 0)

theorem aligned (rsp p q : Nat) (start : rsp % 16 = 8) (room : 8 * slots p q ≤ rsp) : (rsp - 8 * slots p q) % 16 = 0 := by
  unfold slots at *; split at room <;> split <;> omega

-- The prologue saves the registers of l (`xlCs`), the body writes at most those of w (cell
-- 230 and the pins), and the epilogue takes them back.
def framed (body : File → File) (l : List Nat) (m : Machine) : Machine :=
  popAll l { reg := body m.reg, stack := (pushAll l m).stack }

theorem prologue_sound (body : File → File) (w l : List Nat) (m : Machine) (writes : ∀ f x, x ∉ w → body f x = f x)
    (all : ∀ x ∈ w, 12 ≤ x → x ∈ l) :
    (framed body l m).stack = m.stack ∧ ∀ x, 12 ≤ x → (framed body l m).reg x = m.reg x := by
  have p := popAll_pushAll l m (body m.reg)
  refine ⟨p.1, fun x hx => ?_⟩
  simp only [framed]; rw [p.2 x]
  by_cases h : x ∈ l
  · rw [ite_eq_left h]
  · rw [ite_eq_right h]; exact writes _ _ fun a => h (all x a hx)

-- A callee that uses the scratch registers: the worst that is allowed.
def busy : Callee where
  out m x := if 19 ≤ x ∧ x ≤ 28 then m x else if x = 0 then m 0 + 10 * m 1 else 99
  keeps := by intro m x a b; simp [a, b]

def plain : State := { reg := fun x => x + 1, slot := fun _ => 0 }

-- f(x1, x0) with moves that never look at the save area: x1 gets the new x0.
theorem argument_swap_counterexample :
    ∃ (s : State), (set (set s.reg 0 (s.reg 1)) 1 (set s.reg 0 (s.reg 1) 0)) 1 ≠ s.reg 0 :=
  ⟨plain, by decide⟩

-- x30 at sp and xN at sp + 8 * N: x0 overwrites the return address.
theorem link_slot_counterexample :
    ∃ (s : State), let at_ := fun x => if x = 30 then 0 else 8 * x
      ([30, 0, 1].foldl (load at_) ([30, 0, 1].foldl (store at_) s)).reg 30 ≠ s.reg 30 :=
  ⟨plain, by decide⟩

-- The compiler parked p * k in x16 before the `if`, but the call did not count it as in
-- use. The code after the `if` still takes x16 for the product.
theorem parked_product_counterexample :
    ∃ (c : Callee) (s : State) (facts : List (Nat × Nat)),
      Holds facts s.reg ∧ (∀ f ∈ facts, Live 2 9 true f.1) ∧ ¬Holds facts (call c 2 9 false [0, 1] s).reg := by
  refine ⟨busy, plain, [(16, 17)], by simp [Holds, plain], by simp [Live], fun h => ?_⟩
  have := h (16, 17) (by simp)
  revert this; decide

-- The first operand of a Float operation waits in d0 (32) while the index of the second
-- one calls. The callee may write d0, and nothing saves it.
theorem float_operand_counterexample :
    ∃ (c : Callee) (s : State), (call c 2 9 true [0, 1] s).reg 32 ≠ s.reg 32 :=
  ⟨busy, plain, by decide⟩

-- The same for a comparison whose flags are read after the call.
theorem pending_flags_counterexample :
    ∃ (c : Callee) (s : State), (call c 2 9 true [0, 1] s).reg 31 ≠ s.reg 31 :=
  ⟨busy, plain, by decide⟩

-- The result in an odd register before the pairs are loaded: LDP x8, x9 overwrites it.
theorem odd_result_counterexample :
    ∃ (c : Callee) (s : State), let e := entry 2 9 false [0, 1] s
      let after := c.out e.reg
      ((30 :: pairs 2 9 false).foldl (load addr) { e with reg := set after 9 (after 0) }).reg 9 ≠ after 0 :=
  ⟨busy, plain, by decide⟩

-- The result in x16 while a product is parked there: why `free` is needed.
theorem parked_result_counterexample :
    ∃ (c : Callee) (s : State),
      (call c 2 16 true [0, 1] s).reg 16 ≠ c.out (entry 2 16 true [0, 1] s).reg 0 :=
  ⟨busy, plain, by decide⟩

-- x86-64 with one move after the other, for the arguments (r1, r0): `free` is missing.
theorem x64_order_counterexample :
    ∃ (m : File), set (set m 0 (m 1)) 1 (set m 0 (m 1) 0) 1 ≠ m 0 :=
  ⟨fun x => x + 1, by decide⟩

-- XCHG for the arguments (r1, r0) without `xlSw`: the second one is exchanged again.
theorem x64_rename_counterexample :
    ∃ (m : File), let once := fun x => m (swap 0 1 x)
      (fun x => once (swap 1 0 x)) 0 ≠ m 1 :=
  ⟨fun x => x + 1, by decide⟩

-- XCHG while a move is still possible: the argument for r0 is in r12, which nobody restores.
theorem x64_exchange_counterexample :
    ∃ (m : File) (args : List Arg) (a : Arg), a ∈ args ∧ a.at_ ≠ a.to ∧ (∀ b ∈ args, m b.at_ = b.val) ∧
      (∀ b ∈ args, b.to ≠ 12) ∧ m (swap a.to a.at_ 12) ≠ m 12 :=
  ⟨fun x => x + 1, [⟨0, 12, 13⟩], ⟨0, 12, 13⟩, by simp, by decide, by simp, by simp, by decide⟩

-- r1 is read after the call but is not in the saved set.
theorem x64_unsaved_counterexample :
    ∃ (out : File → File) (m : Machine), (callX64 out [2, 6] 0 m.reg m).reg 1 ≠ m.reg 1 :=
  ⟨busy.out, { reg := fun x => x + 1, stack := [] }, by decide⟩

-- The register of the result is in the saved set: its POP comes after the result.
theorem x64_result_counterexample :
    ∃ (out : File → File) (m : Machine), (callX64 out [1, 2] 2 m.reg m).reg 2 ≠ out m.reg 0 :=
  ⟨busy.out, { reg := fun x => x + 1, stack := [] }, by decide⟩

-- The pushes of the prologue are not counted: one there and one here need another slot.
theorem x64_alignment_counterexample :
    ∃ (rsp p q : Nat), rsp % 16 = 8 ∧ (rsp - 8 * (p + slots 0 q)) % 16 ≠ 0 :=
  ⟨1000, 1, 1, by decide⟩

-- The body writes r12, which the prologue did not save.
theorem x64_prologue_counterexample :
    ∃ (body : File → File) (m : Machine), (framed body [13] m).reg 12 ≠ m.reg 12 :=
  ⟨fun f => set f 12 0, { reg := fun x => x + 1, stack := [] }, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``addr_injective, ``addr_pair, ``moves_sound, ``call_sound, ``join_sound, ``step_placed, ``step_other,
    ``stuck_cycle, ``step_closes, ``step_exists, ``moves_x64_sound, ``popAll_pushAll, ``callX64_sound, ``aligned, ``prologue_sound, ``argument_swap_counterexample, ``link_slot_counterexample,
    ``parked_product_counterexample, ``float_operand_counterexample, ``pending_flags_counterexample, ``odd_result_counterexample,
    ``parked_result_counterexample, ``x64_order_counterexample, ``x64_rename_counterexample, ``x64_exchange_counterexample,
    ``x64_unsaved_counterexample, ``x64_result_counterexample, ``x64_alignment_counterexample, ``x64_prologue_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopCall: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopCall
