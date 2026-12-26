import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.TapeDisjoint

/-! Pre-flight slice bounds and write-disjointness validation (`op = 6`, `exec_slice_guard_cmd`)
in `runtime/sys_metal_graph.m`.

`exec_compute_cmd` passes `need = 0` to `fire_metal_get_buf_ctx`, which only checks `off <= buf_len`.
Before a barrier-free wave of concurrent dispatches over sub-allocated slices of a shared buffer,
`op = 6` (`slice_guard`) validates up to 5 slices `(buf, off, len, write)`:
  1. `buf` is a live buffer (`bufLen buf = some cap`), `off <= cap`, and `len <= cap - off`
     (overflow-free 64-bit bounds check, rejecting handle 0 and freed handles even for `len = 0`), and
  2. for every pair `i < j` on the same buffer handle where either slice writes and both have
     `len > 0`, `off_i + len_i <= off_j` or `off_j + len_j <= off_i` (negation of `bi < ej && bj < ei`).

This is a hand-written model of `exec_slice_guard_cmd`. It assumes distinct buffer handles refer to
disjoint backing memory and that kernels stay within their declared `[off, off + len)` byte slices. -/

def U64_MOD : Nat := 2 ^ 64

structure Slice where
  buf : Nat
  off : Nat
  len : Nat
  writes : Bool
  deriving DecidableEq, Repr

/-- Exact bounds predicate of `fire_metal_get_buf_ctx(ctx, buf, off, len)`: `bufLen` returns
`none` for handle 0 and freed buffers, and `some cap` for live buffers of logical length `cap`. -/
def inBounds (bufLen : Nat → Option Nat) (s : Slice) : Prop :=
  ∃ cap, bufLen s.buf = some cap ∧ s.off ≤ cap ∧ s.len ≤ cap - s.off

def inBoundsBool (bufLen : Nat → Option Nat) (s : Slice) : Bool :=
  match bufLen s.buf with
  | none => false
  | some cap => decide (s.off ≤ cap) && decide (s.len ≤ cap - s.off)

/-- Byte index `b` belongs to the half-open slice `[s.off, s.off + s.len)`. -/
def bytesOf (s : Slice) (b : Nat) : Prop :=
  s.off ≤ b ∧ b < s.off + s.len

/-- Exact pairwise check of `exec_slice_guard_cmd`: returns `false` iff same buffer, at least one
writes, both have positive length, and `bi < ej ∧ bj < ei`. -/
def pairOkBool (s1 s2 : Slice) : Bool :=
  if s1.buf != s2.buf then true
  else if !(s1.writes || s2.writes) then true
  else if s1.len == 0 || s2.len == 0 then true
  else !(decide (s1.off < s2.off + s2.len) && decide (s2.off < s1.off + s1.len))

/-- No data race (WAW, RAW, or WAR) between two slices on any byte of the same buffer. -/
def raceFreePair (s1 s2 : Slice) : Prop :=
  s1.buf = s2.buf → (s1.writes = true ∨ s2.writes = true) → ∀ b, ¬ (bytesOf s1 b ∧ bytesOf s2 b)

def allPairsOk : List Slice → Bool
  | [] => true
  | s :: rest => rest.all (pairOkBool s) && allPairsOk rest

/-- Executable model of `exec_slice_guard_cmd`. -/
def sliceGuardCheck (bufLen : Nat → Option Nat) (slices : List Slice) : Bool :=
  decide (1 ≤ slices.length) && decide (slices.length ≤ 5) &&
  slices.all (inBoundsBool bufLen) && allPairsOk slices

/-! ### Positive soundness theorems -/

/-- Subtracting before comparing guarantees `off + len` fits in `cap` and never wraps `uint64_t`. -/
theorem bounds_no_u64_overflow {bufLen : Nat → Option Nat} {s : Slice} {cap : Nat}
    (hlive : bufLen s.buf = some cap) (hcap : cap < U64_MOD) (hb : inBounds bufLen s) :
    s.off + s.len ≤ cap ∧ (s.off + s.len) % U64_MOD = s.off + s.len := by
  obtain ⟨cap', hlive', hoff, hlen⟩ := hb
  rw [hlive] at hlive'
  cases hlive'
  have hsum : s.off + s.len ≤ cap := by omega
  exact ⟨hsum, Nat.mod_eq_of_lt (by omega)⟩

/-- Every byte inside an accepted slice is strictly below the live buffer's logical length. -/
theorem bounds_all_bytes_valid {bufLen : Nat → Option Nat} {s : Slice} {cap : Nat}
    (hlive : bufLen s.buf = some cap) (hb : inBounds bufLen s) {b : Nat} (hm : bytesOf s b) :
    b < cap := by
  obtain ⟨cap', hlive', hoff, hlen⟩ := hb
  rw [hlive] at hlive'
  cases hlive'
  obtain ⟨_, hlt⟩ := hm
  omega

theorem inBoundsBool_iff (bufLen : Nat → Option Nat) (s : Slice) :
    inBoundsBool bufLen s = true ↔ inBounds bufLen s := by
  unfold inBoundsBool inBounds
  cases h : bufLen s.buf with
  | none => simp
  | some cap => simp

/-- If `pairOkBool` accepts two slices, they share no byte whenever they target the same buffer
and at least one writes (ruling out WAW, RAW, and WAR hazards). -/
theorem pairOk_implies_raceFree {s1 s2 : Slice} (h : pairOkBool s1 s2 = true) :
    raceFreePair s1 s2 := by
  intro hbuf hw b ⟨⟨h1a, h1b⟩, ⟨h2a, h2b⟩⟩
  have hlen1 : (s1.len == 0) = false := by simp; omega
  have hlen2 : (s2.len == 0) = false := by simp; omega
  have hw' : (s1.writes || s2.writes) = true := by
    rcases hw with h1 | h2
    · simp [h1]
    · simp [h2]
  have hlt1 : decide (s1.off < s2.off + s2.len) = true := by simp; omega
  have hlt2 : decide (s2.off < s1.off + s1.len) = true := by simp; omega
  simp [pairOkBool, hbuf, hw', hlen1, hlen2, hlt1, hlt2] at h

theorem allPairsOk_sound {slices : List Slice} (h : allPairsOk slices = true) :
    ∀ i j (hi : i < slices.length) (hj : j < slices.length), i < j →
      raceFreePair slices[i] slices[j] := by
  induction slices with
  | nil => intro i j hi; cases hi
  | cons s rest ih =>
    simp only [allPairsOk, Bool.and_eq_true, List.all_eq_true] at h
    intro i j hi hj hlt
    cases i with
    | zero =>
      cases j with
      | zero => omega
      | succ j' =>
        have hj' : j' < rest.length := by simp at hj; omega
        simp only [List.getElem_cons_zero, List.getElem_cons_succ]
        exact pairOk_implies_raceFree (h.1 rest[j'] (List.getElem_mem hj'))
    | succ i' =>
      cases j with
      | zero => omega
      | succ j' =>
        simp only [List.getElem_cons_succ]
        exact ih h.2 i' j' (by simp at hi; omega) (by simp at hj; omega) (by omega)

/-- Full soundness of `exec_slice_guard_cmd`: acceptance implies every slice targets a live buffer
within bounds (with zero 64-bit wraparound) and every distinct pair of slices is race-free. -/
theorem sliceGuardCheck_sound {bufLen : Nat → Option Nat} {slices : List Slice}
    (h : sliceGuardCheck bufLen slices = true) :
    (1 ≤ slices.length ∧ slices.length ≤ 5) ∧
    (∀ s, s ∈ slices → inBounds bufLen s) ∧
    (∀ i j (hi : i < slices.length) (hj : j < slices.length), i < j →
      raceFreePair slices[i] slices[j]) := by
  simp only [sliceGuardCheck, Bool.and_eq_true, decide_eq_true_eq, List.all_eq_true] at h
  obtain ⟨⟨⟨hlo, hhi⟩, hb⟩, hp⟩ := h
  refine ⟨⟨hlo, hhi⟩, ?_, allPairsOk_sound hp⟩
  intro s hs
  exact (inBoundsBool_iff bufLen s).1 (hb s hs)

def sampleBufs : Nat → Option Nat
  | 1 => some 64
  | _ => none

/-- Overlapping read-only slices on the same live buffer are accepted (shared read tables). -/
theorem read_read_overlap_allowed :
    sliceGuardCheck sampleBufs
      [⟨1, 0, 48, false⟩, ⟨1, 16, 48, false⟩] = true := by decide

/-- Adjacent half-open write slices `[0, 32)` and `[32, 64)` touch without overlapping and pass. -/
theorem adjacent_write_slices_allowed :
    sliceGuardCheck sampleBufs
      [⟨1, 0, 32, true⟩, ⟨1, 32, 32, true⟩] = true := by decide

/-- A zero-length write slice inside another write slice accesses zero bytes and passes. -/
theorem zero_len_slice_allowed :
    sliceGuardCheck sampleBufs
      [⟨1, 0, 64, true⟩, ⟨1, 16, 0, true⟩] = true := by decide

/-! ### Negative counterexamples -/

/-- A freed or null buffer handle (`bufLen h = none`) is rejected even for `off = 0, len = 0`. -/
theorem freed_buffer_zero_len_rejected :
    sliceGuardCheck sampleBufs [⟨2, 0, 0, false⟩] = false ∧
    sliceGuardCheck sampleBufs [⟨0, 0, 0, false⟩] = false := by decide

/-- Checking only `off <= cap` (`need = 0`, as in `exec_compute_cmd`) accepts an out-of-bounds
slice whose byte range exceeds the buffer length. -/
theorem need_zero_allows_oob :
    let s : Slice := ⟨1, 32, 33, true⟩
    s.off ≤ 64 ∧ ¬ inBounds sampleBufs s ∧ ∃ b, bytesOf s b ∧ 64 ≤ b := by
  refine ⟨by decide, ?_, 64, ?_, by decide⟩
  · simp [inBounds, sampleBufs]
  · simp [bytesOf]

/-- Checking wrapped 64-bit `(off + len) % 2^64 <= cap` without subtraction accepts a huge
overflowing length, whereas `sliceGuardCheck` rejects it. -/
theorem wrapping_add_bounds_unsound :
    let s : Slice := ⟨1, 16, U64_MOD - 8, true⟩
    (s.off + s.len) % U64_MOD ≤ 64 ∧
    sliceGuardCheck sampleBufs [s] = false := by
  constructor
  · simp [U64_MOD]
  · simp [sliceGuardCheck, inBoundsBool, sampleBufs, U64_MOD]

/-- Checking only write-write overlap (ignoring read-write) accepts a RAW/WAR race on byte 31,
whereas `sliceGuardCheck` rejects it. -/
theorem write_write_only_allows_raw_race :
    let r : Slice := ⟨1, 0, 32, false⟩
    let w : Slice := ⟨1, 31, 16, true⟩
    !(r.writes && w.writes) = true ∧
    (bytesOf r 31 ∧ bytesOf w 31) ∧
    sliceGuardCheck sampleBufs [r, w] = false := by
  refine ⟨by decide, ⟨by simp [bytesOf], by simp [bytesOf]⟩, by decide⟩

/-- Off-by-one overlap (`[0, 32)` and `[31, 63)`) shares byte 31 and is rejected. -/
theorem off_by_one_overlap_rejected :
    let s1 : Slice := ⟨1, 0, 32, true⟩
    let s2 : Slice := ⟨1, 31, 32, true⟩
    (bytesOf s1 31 ∧ bytesOf s2 31) ∧
    sliceGuardCheck sampleBufs [s1, s2] = false := by
  refine ⟨⟨by simp [bytesOf], by simp [bytesOf]⟩, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``bounds_no_u64_overflow, ``bounds_all_bytes_valid, ``inBoundsBool_iff,
    ``pairOk_implies_raceFree, ``allPairsOk_sound, ``sliceGuardCheck_sound,
    ``read_read_overlap_allowed, ``adjacent_write_slices_allowed, ``zero_len_slice_allowed,
    ``freed_buffer_zero_len_rejected, ``need_zero_allows_oob, ``wrapping_add_bounds_unsound,
    ``write_write_only_allows_raw_race, ``off_by_one_overlap_rejected]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.TapeDisjoint: audited {thms.length} theorems"

run_cmd auditAll

end Fire.TapeDisjoint
