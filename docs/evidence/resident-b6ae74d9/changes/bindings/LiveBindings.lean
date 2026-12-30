import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveBindings

abbrev Raw := Nat → Nat
abbrev Tag := Fin 8
abbrev Value := Fin 268435456

structure Entry where
  tag : Tag
  value : Value

def tag (i : Nat) : Tag := ⟨i % 8, Nat.mod_lt _ (by decide)⟩
def address (k : Nat) (e : Entry) : Nat := 8 * k + e.tag.val

-- Zero is empty. A populated 32-bit slot contains the 28-bit payload,
-- a presence bit and the three low bits of the actual word index.
def pack : Option Entry → Nat
  | none => 0
  | some e => 16 * e.value.val + 8 + e.tag.val

theorem packing (e : Entry) :
    pack (some e) < 2^32 ∧ pack (some e) ≠ 0 ∧
    pack (some e) / 16 = e.value.val ∧ pack (some e) % 16 = 8 + e.tag.val := by
  have := e.value.isLt
  have := e.tag.isLt
  simp only [pack]
  omega

theorem address_exact (k i : Nat) (e : Entry) :
    address k e = i ↔ k = i / 8 ∧ e.tag = tag i := by
  simp only [address, tag, Fin.ext_iff]
  omega

def put {α : Type} (a : Nat → α) (i : Nat) (x : α) : Nat → α :=
  fun j => if j = i then x else a j

structure State where
  raw : Raw
  slots : Nat → Option Entry

def empty (raw : Raw) : State := ⟨raw, fun _ => none⟩

def inside (top i : Nat) : Bool := 1024 ≤ i && i < top

def Valid (top : Nat) (s : State) : Prop :=
  ∀ k e, s.slots k = some e → inside top (address k e)

def read (s : State) (i : Nat) : Nat :=
  match s.slots (i / 8) with
  | none => s.raw i
  | some e => if e.tag = tag i then e.value.val else s.raw i

def conflict (s : State) (i : Nat) : Bool :=
  match s.slots (i / 8) with
  | none => false
  | some e => e.tag != tag i

def store (top : Nat) (s : State) (i x : Nat) : State :=
  if !inside top i || conflict s i then
    { s with raw := put s.raw i x }
  else if h : x < 268435456 then
    { s with slots := put s.slots (i / 8) (some ⟨tag i, ⟨x, h⟩⟩) }
  else
    ⟨put s.raw i x, put s.slots (i / 8) none⟩

variable {top i x j : Nat} {s : State}

theorem empty_valid (top : Nat) (raw : Raw) : Valid top (empty raw) := by
  simp [Valid, empty]

theorem valid_store (v : Valid top s) : Valid top (store top s i x) := by
  unfold store
  split
  · exact v
  next allowed =>
    have allowed' : inside top i := by
      simp at allowed
      exact allowed.1
    split
    · intro k e occupied
      simp only [put] at occupied
      split at occupied
      · rename_i same
        subst k
        cases occupied
        rw [(address_exact _ i _).mpr ⟨rfl, rfl⟩]
        exact allowed'
      · exact v k e occupied
    · intro k e occupied
      simp only [put] at occupied
      split at occupied
      · contradiction
      · exact v k e occupied

theorem outside_raw (v : Valid top s) (outside : inside top i = false) :
    read s i = s.raw i := by
  unfold read
  split
  · rfl
  next e found =>
    split
    next hit =>
      have h := v _ _ found
      rw [(address_exact _ i _).mpr ⟨rfl, hit⟩, outside] at h
      contradiction
    · rfl

theorem read_own (v : Valid top s) : read (store top s i x) i = x := by
  unfold store
  split
  next bypass =>
    simp at bypass
    rcases bypass with out | busy
    · exact (outside_raw (s := { s with raw := put s.raw i x }) v out).trans
        (by simp [put])
    · cases h : s.slots (i / 8) with
      | none => simp [conflict, h] at busy
      | some e =>
        simp [conflict, h] at busy
        simp [read, h, busy, put]
  · split <;> simp [read, put]

theorem independent (ne : j ≠ i) : read (store top s i x) j = read s j := by
  unfold store
  split
  · simp [read, put, ne]
  next allowed =>
    have free : conflict s i = false := by
      simp at allowed
      exact allowed.2
    by_cases group : j / 8 = i / 8
    · have different : tag i ≠ tag j := by
        simp only [tag, ne_eq, Fin.ext_iff]
        omega
      have old : read s j = s.raw j := by
        cases h : s.slots (i / 8) with
        | none => simp [read, group, h]
        | some e =>
          simp [conflict, h] at free
          simp [read, group, h, free, different]
      rw [old]
      split <;> simp [read, put, group, different, ne]
    · split <;> simp [read, put, group, ne]

theorem read_store (v : Valid top s) :
    read (store top s i x) = put (read s) i x := by
  funext j
  by_cases h : j = i
  · subst j
    simpa [put] using read_own (i := i) (x := x) v
  · simpa [put, h] using independent (top := top) (s := s) (x := x) h

abbrev Edit := Nat × Nat

def replay (top : Nat) (s : State) : List Edit → State
  | [] => s
  | (i, x) :: xs => replay top (store top s i x) xs

def direct (raw : Raw) : List Edit → Raw
  | [] => raw
  | (i, x) :: xs => direct (put raw i x) xs

theorem arbitrary_writes (v : Valid top s) (xs : List Edit) :
    Valid top (replay top s xs) ∧ read (replay top s xs) = direct (read s) xs := by
  induction xs generalizing s with
  | nil => exact ⟨v, rfl⟩
  | cons w xs ih =>
    obtain ⟨i, x⟩ := w
    obtain ⟨ok, eq⟩ := ih (valid_store (i := i) (x := x) v)
    rw [read_store v] at eq
    exact ⟨ok, eq⟩

theorem conflict_preserved (busy : conflict s i) :
    (store top s i x).slots = s.slots ∧
    (store top s i x).raw = put s.raw i x := by
  simp [store, busy]

theorem oversized_clears (within : inside top i) (free : conflict s i = false)
    (large : 268435456 ≤ x) :
    (store top s i x).slots (i / 8) = none ∧ (store top s i x).raw i = x := by
  simp [store, within, free, Nat.not_lt.mpr large, put]

-- Visit the actual occupied slots. Use the stored tag to recover each
-- destination, even for a partial group at the upper arena boundary.
def flush (s : State) (keys : List Nat) : Raw :=
  keys.foldr (fun k raw => match s.slots k with
    | none => raw
    | some e => put raw (address k e) e.value.val) s.raw

def materialize (top : Nat) (s : State) : State :=
  empty (flush s ((List.range ((top + 7) / 8)).filter (· ≥ 1024 / 8)).reverse)

theorem flush_at (s : State) (keys : List Nat) (i : Nat) :
    flush s keys i = if i / 8 ∈ keys then read s i else s.raw i := by
  induction keys with
  | nil => simp [flush]
  | cons k keys ih =>
    simp only [flush, List.foldr_cons, List.mem_cons] at *
    by_cases group : i / 8 = k
    · subst k
      cases h : s.slots (i / 8) with
      | none => simp [ih, read, h]
      | some e =>
        by_cases hit : e.tag = tag i
        · have dest := (address_exact (i / 8) i e).mpr ⟨rfl, hit⟩
          simp [put, dest, read, h, hit]
        · have miss : i ≠ address (i / 8) e :=
            fun he => hit ((address_exact _ _ _).mp he.symm).2
          simp [put, miss, ih, read, h, hit]
    · cases h : s.slots k with
      | none => simp [group, ih]
      | some e =>
        have miss : i ≠ address k e :=
          fun he => group ((address_exact _ _ _).mp he.symm).1.symm
        simp [put, miss, group, ih]

theorem materialized (v : Valid top s) :
    (materialize top s).raw = read s ∧ (materialize top s).slots = fun _ => none := by
  refine ⟨?_, rfl⟩
  funext i
  simp only [materialize, empty, flush_at, List.mem_reverse, List.mem_filter,
    List.mem_range, decide_eq_true_eq]
  split
  · rfl
  · exact (outside_raw v (by simp [inside]; omega)).symm

theorem flush_after_writes (v : Valid top s) (xs : List Edit) :
    read (materialize top (replay top s xs)) = direct (read s) xs := by
  obtain ⟨ok, eq⟩ := arbitrary_writes v xs
  exact (materialized ok).1.trans eq

-- A branch logs the prior logical value for each mutation and replays
-- those entries in reverse order. Repeated addresses require no special case.
def undo (top : Nat) (s : State) : List Edit → List Edit
  | [] => []
  | (i, x) :: xs => undo top (store top s i x) xs ++ [(i, read s i)]

theorem replay_append (top : Nat) (s : State) (xs ys : List Edit) :
    replay top s (xs ++ ys) = replay top (replay top s xs) ys := by
  induction xs generalizing s with
  | nil => rfl
  | cons w xs ih => exact ih (store top s w.1 w.2)

theorem rollback (v : Valid top s) (xs : List Edit) :
    read (replay top (replay top s xs) (undo top s xs)) = read s := by
  induction xs generalizing s with
  | nil => rfl
  | cons w xs ih =>
    obtain ⟨i, x⟩ := w
    have next := valid_store (i := i) (x := x) v
    have after := (arbitrary_writes next xs).1
    have restored := (arbitrary_writes after (undo top (store top s i x) xs)).1
    rw [undo, replay_append, replay, replay, replay, read_store restored, ih next, read_store v]
    funext j
    by_cases h : j = i <;> simp [put, h]

-- Arithmetic forms of the active-root guard, packed load and insertion
-- check. Bit operations use division/remainder by the indicated powers of two.
theorem packed_read (v : Valid top s) (i : Nat) :
    let u := pack (s.slots (i / 8))
    (if inside top i ∧ u % 16 = 8 + i % 8 then u / 16 else s.raw i) = read s i := by
  dsimp only
  by_cases active : inside top i
  · cases h : s.slots (i / 8) with
    | none => simp [pack, read, h, active]; omega
    | some e =>
      obtain ⟨_, _, value, code⟩ := packing e
      simp [read, h, active, value, code, tag, Fin.ext_iff]
  · have out : inside top i = false := by simpa using active
    simp [out, outside_raw v out]

theorem packed_free (s : State) (i : Nat) :
    let u := pack (s.slots (i / 8))
    (u = 0 ∨ u % 16 = 8 + i % 8) ↔ conflict s i = false := by
  dsimp only
  cases h : s.slots (i / 8) with
  | none => simp [pack, conflict, h]
  | some e =>
    obtain ⟨_, present, _, code⟩ := packing e
    simp [conflict, h, present, code, tag, Fin.ext_iff]

theorem slot_bounds (hi : top ≤ 8388608) (ok : inside top i) :
    1024 / 8 ≤ i / 8 ∧ i / 8 < (top + 7) / 8 ∧ (top + 7) / 8 ≤ 8388608 / 8 := by
  simp [inside] at ok
  omega

theorem writeback_destination (v : Valid top s) {k : Nat} {e : Entry}
    (occupied : s.slots k = some e) :
    8 * k + pack (some e) % 8 = address k e ∧
    1024 ≤ address k e ∧ address k e < top := by
  have ok := v k e occupied
  simp [inside] at ok
  refine ⟨?_, ok⟩
  have := e.tag.isLt
  simp only [pack, address]
  omega

-- A flush between mutation and restoration changes the representation,
-- but the same logical undo log is still sufficient.
theorem rollback_after_flush (v : Valid top s) (xs : List Edit) :
    read (replay top (materialize top (replay top s xs)) (undo top s xs)) = read s := by
  have after := (arbitrary_writes v xs).1
  have ok : Valid top (materialize top (replay top s xs)) := empty_valid _ _
  rw [(arbitrary_writes ok _).2, flush_after_writes v, ← (arbitrary_writes v xs).2,
    ← (arbitrary_writes after _).2, rollback v]

-- Small countermodels for incorrect reductions of the overlay protocol.
def baseline := empty (fun _ => 77)

theorem zero_counterexample :
    let s := store 1045 baseline 1040 0
    s.raw 1040 ≠ read s 1040 ∧ read s 1040 = 0 ∧ pack (s.slots 130) = 8 := by decide

theorem collision_counterexample :
    let s := store 1045 baseline 1040 3
    let t := store 1045 s 1044 4
    1040 / 8 = 1044 / 8 ∧ read s 1044 ≠ read s 1040 ∧
    read t 1040 = 3 ∧ read t 1044 = 4 ∧ t.raw 1044 = 4 ∧ t.raw 1040 = 77 := by decide

theorem oversized_counterexample :
    let s := store 1045 baseline 1040 268435455
    let stale := { s with raw := put s.raw 1040 268435456 }
    let t := store 1045 s 1040 268435456
    read stale 1040 ≠ 268435456 ∧ read t 1040 = 268435456 ∧
    pack (t.slots 130) = 0 ∧ read (store 1045 s 1044 268435456) 1040 = 268435455 := by
  decide

theorem bypass_counterexample :
    let s := store 1045 (store 1045 baseline 1023 5) 1045 6
    s.raw 1023 = 5 ∧ s.raw 1045 = 6 ∧ pack (s.slots 127) = 0 ∧
    pack (s.slots 130) = 0 := by decide

theorem tail_counterexample :
    let s := store 1045 baseline 1044 7
    1044 / 8 ≥ 1045 / 8 ∧ s.raw 1044 ≠ read s 1044 ∧
    1044 / 8 < (1045 + 7) / 8 := by decide

theorem raw_undo_counterexample :
    let s := store 1045 baseline 1040 8
    let t := store 1045 s 1040 9
    read (store 1045 t 1040 (s.raw 1040)) 1040 ≠ read s 1040 ∧
    read (store 1045 t 1040 (read s 1040)) 1040 = read s 1040 := by decide

theorem undo_order_counterexample :
    let xs := [(1040, 8), (1040, 9)]
    let t := replay 1045 baseline xs
    let log := undo 1045 baseline xs
    read (replay 1045 t log.reverse) 1040 ≠ read baseline 1040 ∧
    read (replay 1045 t log) 1040 = read baseline 1040 := by decide

run_cmd do
  let thms := [
    ``packing, ``address_exact, ``empty_valid,
    ``valid_store, ``outside_raw, ``read_own,
    ``independent, ``read_store, ``arbitrary_writes,
    ``conflict_preserved, ``oversized_clears, ``flush_at,
    ``materialized, ``flush_after_writes, ``replay_append,
    ``rollback, ``packed_read, ``packed_free,
    ``slot_bounds, ``writeback_destination, ``rollback_after_flush,
    ``zero_counterexample, ``collision_counterexample, ``oversized_counterexample,
    ``bypass_counterexample, ``tail_counterexample, ``raw_undo_counterexample,
    ``undo_order_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveBindings: audited {thms.length} theorems"
end Fire.LiveBindings
