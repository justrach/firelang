import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- What a register loop remembers about its registers (bootstrap/loop.fire):
--   * cells 185..187: a register holds the word at a literal offset of a slice (`loopImmLd`, `loopStore`)
--   * cells 188/189 and 216/217: x20 or x21 holds slice pointer + index register (`lUp`, `lH`, `lBm`)
-- and which events end such a fact. xloop.fire keeps no word over an instruction that could change it.
--
-- Scope: a model. The table, its events and the rule `next` are written here by hand after the source; that
-- each place in loop.fire that writes a register, stores, calls, joins or jumps back is one of these events is
-- not proved. bench/check_loop_registers.py and bench/check_random_loops.py test the compiler itself.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopFacts

abbrev Word := BitVec 64
abbrev Memory := Word → BitVec 8

structure State where
  reg : Nat → Word
  mem : Memory

/-- The slices of the loop: where each begins, and the bytes that belong to it. -/
structure Slices where
  base : Nat → Word
  owns : Nat → Word → Prop

/-- Two slices of a loop share no byte: the entry of the function refuses slices that overlap. -/
def Slices.Apart (c : Slices) : Prop := ∀ s t a, s ≠ t → c.owns s a → ¬ c.owns t a

def loadWord (mem : Memory) (a : Word) : Word :=
  (List.range 8).foldr (fun k high => (high <<< 8) ||| (mem (a + BitVec.ofNat 64 k)).setWidth 64) 0#64

theorem loadWord_congr {m n : Memory} {a : Word}
    (h : ∀ k, k < 8 → m (a + BitVec.ofNat 64 k) = n (a + BitVec.ofNat 64 k)) : loadWord m a = loadWord n a := by
  simp only [loadWord, List.range, List.range.loop, List.foldr]
  rw [h 0 (by decide), h 1 (by decide), h 2 (by decide), h 3 (by decide), h 4 (by decide), h 5 (by decide),
    h 6 (by decide), h 7 (by decide)]

inductive Fact
  /-- register `r` holds the word at `s + off` -/
  | word (r s : Nat) (off : Word)
  /-- register `r` holds the address `s + i`, `i` a register -/
  | pointer (r s i : Nat)
  deriving DecidableEq

def Fact.holder : Fact → Nat
  | .word r _ _ => r
  | .pointer r _ _ => r

def Fact.names (f : Fact) (r : Nat) : Bool :=
  match f with
  | .word h _ _ => h == r
  | .pointer h _ i => h == r || i == r

def Fact.True (c : Slices) (st : State) : Fact → Prop
  | .word r s off => st.reg r = loadWord st.mem (c.base s + off) ∧
      ∀ k, k < 8 → c.owns s (c.base s + off + BitVec.ofNat 64 k)
  | .pointer r s i => st.reg r = c.base s + st.reg i

abbrev Table := List Fact

def Sound (c : Slices) (st : State) (t : Table) : Prop := ∀ f ∈ t, f.True c st

inductive Event
  /-- any other value goes into `r`: a temporary, a let, a parameter of the next round -/
  | write (r : Nat)
  /-- bytes of slice `s` change; how many and where is not said -/
  | store (s : Nat)
  /-- a call, or an inner loop -/
  | call
  /-- `i := i + k` at the end of a round; every register that holds a pointer over `i` moves with it -/
  | advance (i : Nat) (k : Word)
  | load (r s : Nat) (off : Word)
  | point (r s i : Nat)

def moves (t : Table) (i r : Nat) : Bool :=
  r == i || t.any fun f => match f with
    | .pointer h _ j => h == r && j == i
    | .word .. => false

def set (reg : Nat → Word) (r : Nat) (v : Word) : Nat → Word := fun q => if q = r then v else reg q

/-- What the machine may do in an event. A store writes only into its slice: that is the bound the checker proved. -/
def Step (c : Slices) (t : Table) (a b : State) : Event → Prop
  | .write r => ∃ v, b = { a with reg := set a.reg r v }
  | .store s => b.reg = a.reg ∧ ∀ x, b.mem x ≠ a.mem x → c.owns s x
  | .call => True
  | .advance i k => b.mem = a.mem ∧ b.reg = fun r => if moves t i r then a.reg r + k else a.reg r
  | .load r s off => (∀ k, k < 8 → c.owns s (c.base s + off + BitVec.ofNat 64 k)) ∧
      b = { a with reg := set a.reg r (loadWord a.mem (c.base s + off)) }
  | .point r s i => r ≠ i ∧ b = { a with reg := set a.reg r (c.base s + a.reg i) }

/-- Which facts remain. -/
def next (t : Table) : Event → Table
  | .write r => t.filter fun f => !f.names r
  | .store s => t.filter fun f => match f with
    | .word _ q _ => q != s
    | .pointer .. => true
  | .call => []
  | .advance i _ => t.filter fun f => match f with
    | .word r _ _ => !moves t i r
    | .pointer r _ j => j == i || !(moves t i r || moves t i j)
  | .load r s off => .word r s off :: t.filter fun f => !f.names r
  | .point r s i => .pointer r s i :: t.filter fun f => !f.names r

theorem true_after_write {c : Slices} {st : State} {f : Fact} {r : Nat} {v : Word}
    (h : f.True c st) (hn : f.names r = false) : f.True c { st with reg := set st.reg r v } := by
  cases f with
  | word q s off =>
    have hq : q ≠ r := by simpa [Fact.names] using hn
    exact ⟨by simpa [set, hq] using h.1, h.2⟩
  | pointer q s i =>
    have hq : q ≠ r ∧ i ≠ r := by simpa [Fact.names] using hn
    simpa [Fact.True, set, hq.1, hq.2] using h

/-- One event: what the table still says afterwards is true. -/
theorem step_sound {c : Slices} (hc : c.Apart) {t : Table} {a b : State} {e : Event}
    (ht : Sound c a t) (hs : Step c t a b e) : Sound c b (next t e) := by
  intro f hf
  cases e with
  | write r =>
    obtain ⟨v, rfl⟩ := hs
    simp only [next, List.mem_filter, Bool.not_eq_true'] at hf
    exact true_after_write (ht f hf.1) hf.2
  | store s =>
    obtain ⟨hreg, hmem⟩ := hs
    simp only [next, List.mem_filter] at hf
    have h := ht f hf.1
    cases f with
    | word r q off =>
      have hq : q ≠ s := by simpa using hf.2
      refine ⟨?_, h.2⟩
      rw [hreg, h.1]
      refine loadWord_congr fun k hk => ?_
      by_cases hx : b.mem (c.base q + off + BitVec.ofNat 64 k) = a.mem (c.base q + off + BitVec.ofNat 64 k)
      · exact hx.symm
      · exact absurd (hmem _ hx) (hc q s _ hq (h.2 k hk))
    | pointer r q i => simpa [Fact.True, hreg] using h
  | call => cases hf
  | advance i k =>
    obtain ⟨hmem, hreg⟩ := hs
    simp only [next, List.mem_filter] at hf
    have h := ht f hf.1
    cases f with
    | word r s off =>
      have hm : moves t i r = false := by simpa using hf.2
      exact ⟨by simpa [hreg, hmem, hm] using h.1, h.2⟩
    | pointer r s j =>
      by_cases hj : j = i
      · subst hj
        have hr : moves t j r = true := by
          simp only [moves, Bool.or_eq_true, List.any_eq_true]
          exact Or.inr ⟨_, hf.1, by simp⟩
        have hi : moves t j j = true := by simp [moves]
        have h' : a.reg r = c.base s + a.reg j := h
        simp only [Fact.True, hreg, hr, hi, ite_true, h', BitVec.add_assoc]
      · have hm : moves t i r = false ∧ moves t i j = false := by simpa [hj] using hf.2
        simpa [Fact.True, hreg, hm.1, hm.2] using h
  | load r s off =>
    obtain ⟨hown, rfl⟩ := hs
    simp only [next, List.mem_cons, List.mem_filter, Bool.not_eq_true'] at hf
    cases hf with
    | inl he => subst he; exact ⟨by simp [set], hown⟩
    | inr hr => exact true_after_write (ht f hr.1) hr.2
  | point r s i =>
    obtain ⟨hne, rfl⟩ := hs
    simp only [next, List.mem_cons, List.mem_filter, Bool.not_eq_true'] at hf
    cases hf with
    | inl he => subst he; simp [Fact.True, set, Ne.symm hne]
    | inr hr => exact true_after_write (ht f hr.1) hr.2

/-- A path of the loop. -/
inductive Run (c : Slices) : Table → State → List Event → Table → State → Prop
  | stop (t : Table) (a : State) : Run c t a [] t a
  | more {t u : Table} {a b d : State} {e : Event} {es : List Event} :
      Step c t a b e → Run c (next t e) b es u d → Run c t a (e :: es) u d

theorem run_sound {c : Slices} (hc : c.Apart) {t u : Table} {a b : State} {es : List Event}
    (hr : Run c t a es u b) (ht : Sound c a t) : Sound c b u := by
  induction hr with
  | stop => exact ht
  | more hs _ ih => exact ih (step_sound hc ht hs)

/-- `loopImmLd` answers a read from the table: it gives the word that a load would give. -/
theorem read_from_table {c : Slices} {st : State} {t : Table} {r s : Nat} {off : Word}
    (ht : Sound c st t) (h : Fact.word r s off ∈ t) : st.reg r = loadWord st.mem (c.base s + off) :=
  (ht _ h).1

/-- `lUp` answers an address from the table: `[r, #k]` is the address `s + (i + k)` that the checker proved to
    belong to the slice. -/
theorem address_from_table {c : Slices} {st : State} {t : Table} {r s i : Nat} {k : Word}
    (ht : Sound c st t) (h : Fact.pointer r s i ∈ t) (proved : c.owns s (c.base s + (st.reg i + k))) :
    st.reg r + k = c.base s + (st.reg i + k) ∧ c.owns s (st.reg r + k) := by
  have hr : st.reg r = c.base s + st.reg i := ht _ h
  have he : st.reg r + k = c.base s + (st.reg i + k) := by rw [hr, BitVec.add_assoc]
  exact ⟨he, he ▸ proved⟩

/-- `lMt`: after an `if` a fact remains if both arms end with it. -/
def join (t u : Table) : Table := t.filter fun f => u.contains f

theorem join_sound {c : Slices} {a b : State} {t u : Table} (ha : Sound c a t) (hb : Sound c b u) :
    Sound c a (join t u) ∧ Sound c b (join t u) := by
  constructor <;> intro f hf <;> simp only [join, List.mem_filter, List.contains_iff_mem] at hf
  · exact ha f hf.1
  · exact hb f hf.2

/-- `lSh`: a jump back to code that was compiled with the table `head` needs each of its facts now. -/
theorem back_edge_sound {c : Slices} {st : State} {t head : Table} (ht : Sound c st t)
    (h : ∀ f ∈ head, f ∈ t) : Sound c st head := fun f hf => ht f (h f hf)

/-! ## `lSh` on the cells

A group of cells says one thing. Its first word is the key, 0 if the group says nothing now; the others may then be
left over from another function. Cells 185 to 187 are `[slice + 1, offset, register]`. The groups 188, 190, 216 and
226 have the same form; the pair 193, 194 has its key second. -/

def says : List Nat → List Fact
  | [p, off, r] => if p = 0 then [] else [.word r (p - 1) (BitVec.ofNat 64 off)]
  | _ => []

/-- `lKh`: no claim in the head, or the same words now. -/
def keep (head now : List Nat) : Bool := head.headD 0 == 0 || head == now

/-- `lSn`, once the rule for all groups: each word of the head is 0 or the same now. -/
def wordwise (head now : List Nat) : Bool := (head.zip now).all fun w => w.1 == 0 || w.1 == w.2

theorem says_of_key_zero {g : List Nat} (h : g.headD 0 = 0) : says g = [] := by
  match g with
  | [] | [_] | [_, _] | _ :: _ :: _ :: _ :: _ => rfl
  | [p, off, r] => simp only [List.headD_cons] at h; simp [says, h]

/-- `lKh` lets the jump go only if every claim of the head is a claim now. -/
theorem keep_sound {head now : List Nat} (h : keep head now = true) : ∀ f ∈ says head, f ∈ says now := by
  simp only [keep, Bool.or_eq_true, beq_iff_eq] at h
  cases h with
  | inl hz => rw [says_of_key_zero hz]; intro f hf; cases hf
  | inr he => rw [he]; exact fun f hf => hf

theorem keep_back_edge {c : Slices} {st : State} {head now : List Nat} (h : keep head now = true)
    (ht : Sound c st (says now)) : Sound c st (says head) := back_edge_sound ht (keep_sound h)

/-- What is left over behind a key 0 does not matter. -/
theorem keep_ignores_void (words now : List Nat) : keep (0 :: words) now = true := by simp [keep]

/-- Cell 239 is the pointer + 1 and 240 + k the register + 1 of field k, 0 if it is not loaded: there a word is 0 only
    if it says nothing, and word by word is enough. -/
theorem fields_wordwise_sound {p f q g : Nat} (hp : p ≠ 0) (h : wordwise [p, f] [q, g] = true) (hf : f ≠ 0) :
    q = p ∧ g = f := by
  simp [wordwise, hp, hf] at h
  exact ⟨h.1.symm, h.2.symm⟩

/-! ## One counterexample for each fault: the event that ended a fact, and a table that kept it

Slice 0 is the 64 bytes from address 0x1000. -/

def one : Slices := { base := fun _ => 0x1000#64, owns := fun s a => s = 0 ∧ 0x1000#64 ≤ a ∧ a < 0x1040#64 }

theorem one_apart : one.Apart := fun _ _ _ h hs ht => h (hs.1.trans ht.1.symm)

def zero : Memory := fun _ => 0#8
def ones : Memory := fun a => if 0x1000#64 ≤ a ∧ a < 0x1040#64 then 1#8 else 0#8

theorem in_one (off : Word) (h : ∀ k, k < 8 → 0x1000#64 ≤ 0x1000#64 + off + BitVec.ofNat 64 k ∧
    0x1000#64 + off + BitVec.ofNat 64 k < 0x1040#64) :
    ∀ k, k < 8 → one.owns 0 (one.base 0 + off + BitVec.ofNat 64 k) := fun k hk => ⟨rfl, h k hk⟩

theorem word_zero (reg : Nat → Word) (r : Nat) (hr : reg r = 0#64) :
    Sound one ⟨reg, zero⟩ [.word r 0 0#64] := by
  intro f hf
  cases List.mem_singleton.mp hf
  have hz : 0#64 = loadWord zero (one.base 0 + 0#64) := by decide
  exact ⟨hr.trans hz, in_one 0#64 (by decide)⟩

theorem word_not_ones (reg : Nat → Word) (r : Nat) (hr : reg r = 0#64) :
    ¬ Sound one ⟨reg, ones⟩ [.word r 0 0#64] := by
  intro h
  have h1 : reg r = loadWord ones (one.base 0 + 0#64) := (h _ (List.mem_singleton.mpr rfl)).1
  exact absurd (hr.symm.trans h1) (by decide)

/-- `call_writes_word`: a word loaded once stayed in r11 over a call that wrote the slice (x64, removed). -/
theorem word_kept_over_call_unsound :
    ∃ a b : State, Sound one a [.word 11 0 0#64] ∧ Step one [.word 11 0 0#64] a b .call ∧
      ¬ Sound one b [.word 11 0 0#64] :=
  ⟨⟨fun _ => 0#64, zero⟩, ⟨fun _ => 0#64, ones⟩, word_zero _ _ rfl, trivial, word_not_ones _ _ rfl⟩

/-- `store_after_load`: a store of 8 bytes to the same slice left the word of cell 185. -/
theorem word_kept_over_store_unsound :
    ∃ a b : State, Sound one a [.word 20 0 0#64] ∧ Step one [.word 20 0 0#64] a b (.store 0) ∧
      ¬ Sound one b [.word 20 0 0#64] := by
  refine ⟨⟨fun _ => 0#64, zero⟩, ⟨fun _ => 0#64, ones⟩, word_zero _ _ rfl, ⟨rfl, fun x hx => ?_⟩, word_not_ones _ _ rfl⟩
  refine ⟨rfl, ?_⟩
  by_cases h : 0x1000#64 ≤ x ∧ x < 0x1040#64
  · exact h
  · exact absurd (by simp [ones, zero, h]) hx

def first : Memory := fun a => if a = 0x1000#64 then 1#8 else 0#8

/-- Word by word, a head that knows the word at offset 0 lets a jump go that has the word at offset 8 in that
    register: the 0 of the offset counts as nothing said. -/
theorem wordwise_offset_zero_unsound :
    ∃ (head now : List Nat) (st : State), wordwise head now = true ∧ Sound one st (says now) ∧
      ¬ Sound one st (says head) := by
  refine ⟨[1, 0, 20], [1, 8, 20], ⟨fun _ => 0#64, first⟩, by decide, ?_, fun h => ?_⟩
  · intro f hf
    have hf' : f = .word 20 0 8#64 := by simpa [says] using hf
    subst hf'
    have hz : 0#64 = loadWord first (one.base 0 + 8#64) := by decide
    exact ⟨hz, in_one 8#64 (by decide)⟩
  · have h1 : (0#64 : Word) = loadWord first (one.base 0 + 0#64) := (h (.word 20 0 0#64) (by simp [says])).1
    exact absurd h1 (by decide)

/-- Word by word, what another function left in the cells stops a jump that needs nothing. -/
theorem wordwise_refuses_void :
    ∃ head now : List Nat, wordwise head now = false ∧ keep head now = true ∧ says head = [] :=
  ⟨[0, 8, 20], [0, 16, 20], by decide, by decide, by decide⟩

/-- x21 = slice 0 + x16, x16 = 8. -/
def row : State := ⟨fun r => if r = 21 then 0x1008#64 else if r = 16 then 8#64 else 0#64, zero⟩

theorem row_sound : Sound one row [.pointer 21 0 16] := by
  intro f hf
  cases List.mem_singleton.mp hf
  show (0x1008#64 : Word) = 0x1000#64 + 8#64
  decide

/-- `row_pointer_temporary`: x21 was handed out as a temporary and still counted as the pointer. -/
theorem pointer_kept_over_write_unsound :
    ∃ b : State, Step one [.pointer 21 0 16] row b (.write 21) ∧ ¬ Sound one b [.pointer 21 0 16] := by
  refine ⟨{ row with reg := set row.reg 21 0#64 }, ⟨0#64, rfl⟩, fun h => ?_⟩
  have h1 := h _ (List.mem_singleton.mpr rfl)
  exact absurd (show (0#64 : Word) = 0x1000#64 + 8#64 from h1) (by decide)

/-- `index_in_temporary`: x16 got another index, and the address of the one before was used again. The checker
    proved `s + 16`; `[x21]` is `s + 8`. -/
theorem pointer_kept_over_new_index_unsound :
    ∃ b : State, Step one [.pointer 21 0 16] row b (.write 16) ∧ ¬ Sound one b [.pointer 21 0 16] := by
  refine ⟨{ row with reg := set row.reg 16 16#64 }, ⟨16#64, rfl⟩, fun h => ?_⟩
  have h1 := h _ (List.mem_singleton.mpr rfl)
  exact absurd (show (0x1008#64 : Word) = 0x1000#64 + 16#64 from h1) (by decide)

/-- `row_pointer_word`: a loaded word had taken x20, and the end of the round moved x20 as if it were still the
    pointer over x16, because only cell 188 and not the key in 189 was cleared. -/
theorem word_moved_with_index_unsound :
    ∃ a b : State, Sound one a [.word 20 0 0#64] ∧ b.mem = a.mem ∧
      (b.reg = fun r => if r = 16 ∨ r = 20 then a.reg r + 24#64 else a.reg r) ∧ ¬ Sound one b [.word 20 0 0#64] := by
  refine ⟨⟨fun _ => 0#64, zero⟩, ⟨fun r => if r = 16 ∨ r = 20 then 0#64 + 24#64 else 0#64, zero⟩,
    word_zero _ _ rfl, rfl, rfl, fun h => ?_⟩
  exact absurd (h _ (List.mem_singleton.mpr rfl)).1 (by decide)

/-- `scaled_let_bound`: `o := i * 8` shares the register of `i`. The test that the checker relied on is about `o`; on
    the bare register it lets `i = 8` pass, and the access at `o = 64` is outside the slice. -/
theorem unscaled_test_unsound :
    let i := 8#64
    i ≤ 64#64 - 8#64 ∧ ¬ i * 8#64 ≤ 64#64 - 8#64 ∧ ¬ one.owns 0 (one.base 0 + i * 8#64) := by
  refine ⟨by decide, by decide, fun h => absurd h.2.2 (by decide)⟩

/-- The table from before an `if` is wrong after an arm that wrote the register. -/
theorem table_restored_after_arm_unsound :
    ∃ b : State, Step one [.pointer 21 0 16] row b (.write 21) ∧ Sound one b (next [.pointer 21 0 16] (.write 21)) ∧
      ¬ Sound one b [.pointer 21 0 16] := by
  obtain ⟨b, hs, hn⟩ := pointer_kept_over_write_unsound
  exact ⟨b, hs, step_sound one_apart row_sound hs, hn⟩

/-! ## A jump back goes to a place after the prologue (`loopFunction`)

The prologue pushes the registers that the caller still needs and the exit pops them, once each. `loopFunction`
compiles a loop in one of several ways; in each the target of the jump back is a `pc()` taken after the prologue
(`loopEmit`, `loopStateHoist`, `loopStateBody`). xloop.fire takes every loop head after `xlPv` in the same way. -/

structure Frame where
  saved : List Nat
  reg : Nat
  deriving DecidableEq

def save (f : Frame) : Frame := { f with saved := f.reg :: f.saved }

def restore (f : Frame) : Frame :=
  match f.saved with
  | [] => f
  | r :: rest => ⟨rest, r⟩

def round (body : Nat → Nat) (f : Frame) : Frame := { f with reg := body f.reg }

def rounds (again : Frame → Frame) : Nat → Frame → Frame
  | 0, f => f
  | n + 1, f => rounds again n (again f)

theorem rounds_saved (body : Nat → Nat) (n : Nat) (f : Frame) : (rounds (round body) n f).saved = f.saved := by
  induction n generalizing f with
  | zero => rfl
  | succ n ih => exact ih (round body f)

theorem prologue_once_sound (body : Nat → Nat) (n : Nat) (f : Frame) :
    restore (rounds (round body) n (save f)) = f := by
  simp only [restore, rounds_saved, save]

/-- `saved_once`: the loop jumped to the first instruction of the function. After one round the caller's register is
    lost and its stack is one word longer. -/
theorem prologue_each_round_unsound :
    ∃ (body : Nat → Nat) (f : Frame), restore (rounds (fun g => save (round body g)) 1 (save f)) ≠ f :=
  ⟨fun r => r + 1, ⟨[], 5⟩, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``loadWord_congr,
    ``step_sound,
    ``run_sound,
    ``read_from_table,
    ``address_from_table,
    ``join_sound,
    ``back_edge_sound,
    ``keep_sound,
    ``keep_back_edge,
    ``keep_ignores_void,
    ``fields_wordwise_sound,
    ``word_kept_over_call_unsound,
    ``word_kept_over_store_unsound,
    ``wordwise_offset_zero_unsound,
    ``wordwise_refuses_void,
    ``pointer_kept_over_write_unsound,
    ``pointer_kept_over_new_index_unsound,
    ``word_moved_with_index_unsound,
    ``unscaled_test_unsound,
    ``table_restored_after_arm_unsound,
    ``prologue_once_sound,
    ``prologue_each_round_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopFacts: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopFacts
