import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.WorkerClaims

-- Only the claim pipe changes. Assume FIFO delivery of successful writes,
-- one reader per byte, an initially empty pipe with at least 512 writable
-- bytes, and a single writer. This is a capacity and decoding argument,
-- independent of worker completion order and proof receipt contents.
abbrev Byte := Fin 256

-- (i - 1) mod 256, including wraparound at the discarded wakeup i = 0.
def encode (i : Nat) : Byte := ⟨(i + 255) % 256, Nat.mod_lt _ (by decide)⟩
def decode (b : Byte) : Nat := b.val + 1

theorem roundtrip {i : Nat} (lo : 1 ≤ i) (hi : i ≤ 256) :
    decode (encode i) = i := by
  simp only [decode, encode]
  omega

theorem unique {i j : Nat} (a : 1 ≤ i) (b : i ≤ 256) (c : 1 ≤ j) (d : j ≤ 256)
    (same : encode i = encode j) : i = j := by
  rw [← roundtrip a b, same, roundtrip c d]

-- first is the first actual group after any wakeup. A value of 257
-- represents an empty tail. The wakeup is consumed before workers compete.
def groups (first : Nat) : List Nat := (List.range (257 - first)).map (first + ·)

def stream (wake : Option Nat) (first : Nat) : List Byte :=
  (wake.toList ++ groups first).map encode

def receive (wake : Option Nat) (bytes : List Byte) : List Nat :=
  (bytes.drop wake.toList.length).map decode

theorem ordered (wake : Option Nat) {first : Nat} (positive : 1 ≤ first) :
    receive wake (stream wake first) = groups first := by
  have strip : (stream wake first).drop wake.toList.length = (groups first).map encode := by
    cases wake <;> rfl
  unfold receive
  rw [strip, List.map_map]
  conv => rhs; rw [← List.map_id (groups first)]
  apply List.map_congr_left
  intro i h
  obtain ⟨j, hj, rfl⟩ := List.mem_map.mp h
  have limit := List.mem_range.mp hj
  exact roundtrip (by omega) (by omega)

theorem claim_at (wake : Option Nat) {first j : Nat} (positive : 1 ≤ first)
    (inside : j < 257 - first) :
    (receive wake (stream wake first))[j]? = some (first + j) := by
  rw [ordered wake positive]
  simp [groups, inside]

theorem fits (wake : Option Nat) {first : Nat} (positive : 1 ≤ first) :
    (stream wake first).length ≤ 257 ∧ (stream wake first).length ≤ 512 := by
  cases wake <;> simp [stream, groups] <;> omega

-- Model the next two writes in a stalled exchange. A worker has just
-- consumed a claim and must send a 16-byte receipt before taking another.
-- The writer must finish sending claims before it starts reading receipts.
-- Count claims after the wakeup has been discarded.
def blocked (width sent taken replied : Nat) : Prop :=
  sent < 256 ∧ taken ≤ sent ∧ taken = replied + 1 ∧
  (sent - taken) * width ≤ 512 ∧ 512 < (sent - taken + 1) * width ∧
  replied * 16 ≤ 512 ∧ 512 < (replied + 1) * 16

theorem no_capacity_cycle (sent taken replied : Nat) :
    ¬ blocked 1 sent taken replied := by
  unfold blocked
  omega

-- At 8 bytes per claim the parent can fill the outgoing pipe with 64
-- more claims after a worker has taken 33 and filled the return pipe
-- with 32 receipts. Both next writes are now blocked.
theorem old_width_counterexample :
    256 * 8 > 512 ∧ blocked 8 97 33 32 := by
  unfold blocked
  decide

-- The batch wakeup aliases group 256. A reader treating it as a claim
-- would introduce a spurious group even with an otherwise empty tail.
theorem wakeup_counterexample :
    encode 0 = encode 256 ∧ receive none (stream (some 0) 257) = [256] ∧
      receive (some 0) (stream (some 0) 257) = [] := by decide

theorem wrap_counterexample :
    encode 257 = encode 1 ∧ decode (encode 257) ≠ 257 := by decide

run_cmd do
  let thms := [``roundtrip, ``unique, ``ordered, ``claim_at, ``fits, ``no_capacity_cycle,
    ``old_width_counterexample, ``wakeup_counterexample, ``wrap_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.WorkerClaims: audited {thms.length} theorems"

end Fire.WorkerClaims
