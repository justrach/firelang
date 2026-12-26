import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Executable requests only. A status-2 object can be linked in a private
-- directory while the helper finishes cache publication. Only the controller
-- can confirm it. Assume a faithful per-request pipe (loss is modeled),
-- immutable complete object bytes after EOF and compiler exit, deterministic
-- linking on unchanged inputs, faithful validation and atomic replacement.
-- Cache completion means the publication attempt has returned. It does not
-- imply durable storage. Logical times below express ordering, not latency.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveOverlap

abbrev Bytes := List UInt8
abbrev Output := Option Bytes

structure Request where
  optedIn : Bool
  noticeDelivered : Bool
  complete : Bool
  compilerOK : Bool
  helperOK : Bool

def ready (r : Request) : Bool :=
  r.optedIn && r.noticeDelivered && r.complete && r.compilerOK

def success (r : Request) : Bool := r.complete && r.compilerOK && r.helperOK

-- The first frame and any subsequent receipt are distinct. An unsuccessful
-- helper can have already sent the object, but cannot confirm it.
inductive Frame where
  | final | failed | provisional
  deriving DecidableEq

def frame (r : Request) : Frame :=
  if ready r then .provisional else if success r then .final else .failed

def receipt (r : Request) : Option UInt8 :=
  if ready r then some (if success r then 0 else 1) else none

theorem provisional_requires_ready (r : Request) :
    frame r = .provisional ↔
      r.optedIn ∧ r.noticeDelivered ∧ r.complete ∧ r.compilerOK := by
  simp [frame, ready]
  split <;> simp_all

theorem receipt_mode (r : Request) :
    ((receipt r).isSome = true ↔ frame r = .provisional) ∧
    (receipt r = some 0 ↔ frame r = .provisional ∧ success r) := by
  unfold frame receipt
  split <;> split <;> simp_all

-- Private work may fail (including an exception), reuse a stamped output,
-- or create a new image. Only the last case can cause a rename.
inductive Decision where
  | failed | reuse | linked (image : Bytes)

structure Checks where
  inputs : Bool
  snapshot : Bool
  destination : Bool

def valid (c : Checks) : Bool := c.inputs && c.snapshot && c.destination

-- Either side may finish first. Delay values represent arbitrary interleavings.
-- The initial instant follows EOF and successful compiler exit.
structure Delays where
  cache : Nat
  transfer : Nat
  link : Nat

namespace Delays

def notice : Nat := 1
def published (d : Delays) := notice + 1 + d.cache
def exited (d : Delays) := d.published + 1
def accepted (d : Delays) := d.exited + 1
def confirmed (d : Delays) := d.accepted + 1
def staged (d : Delays) := notice + 1 + d.transfer
def linked (d : Delays) := d.staged + 1 + d.link
def drained (d : Delays) := max d.linked d.confirmed + 1
def checked (d : Delays) := d.drained + 1
def replaced (d : Delays) := d.checked + 1

-- With a final frame, transfer and linking instead begin after acceptance.
def serialReplaced (d : Delays) := d.accepted + 1 + d.transfer + 1 + d.link + 1 + 1

end Delays

-- A receipt read is attempted in the finally block, even on link failure.
-- Missing bytes (including EOF), unexpected bytes and negative receipts
-- invalidate the request. A rejected frame cannot reach the linker.
structure Result where
  visible : Output
  readAttempt : Bool
  restart : Bool
  renamed : Option Nat

def commit (old : Output) (work : Decision) (c : Checks) (read : Bool) (time : Nat) : Result :=
  match work with
  | .linked image =>
    if valid c then ⟨some image, read, false, some time⟩ else ⟨old, read, false, none⟩
  | _ => ⟨old, read, false, none⟩

def run (old : Output) (work : Decision) (c : Checks) (d : Delays)
    (opted : Bool) (f : Frame) (byte : Option UInt8) : Result :=
  match f with
  | .failed => ⟨old, false, false, none⟩
  | .final => commit old work c false d.serialReplaced
  | .provisional =>
    if !opted then ⟨old, false, true, none⟩
    else if byte = some 0 then commit old work c true d.replaced
    else ⟨old, true, true, none⟩

theorem read_exactly_when_staged (old : Output) (w : Decision) (c : Checks) (d : Delays)
    (opted : Bool) (f : Frame) (b : Option UInt8) :
    (run old w c d opted f b).readAttempt = true ↔ opted ∧ f = .provisional := by
  cases f <;> cases opted <;> cases w <;> simp [run, commit] <;> repeat
    first | split | simp

theorem unrequested_rejected (old : Output) (w : Decision) (c : Checks)
    (d : Delays) (b : Option UInt8) :
    run old w c d false .provisional b = ⟨old, false, true, none⟩ := rfl

theorem unconfirmed_discard (old : Output) (w : Decision) (c : Checks)
    (d : Delays) (b : Option UInt8) (bad : b ≠ some 0) :
    run old w c d true .provisional b = ⟨old, true, true, none⟩ := by
  simp [run, bad]

theorem link_failure_discard (old : Output) (c : Checks) (d : Delays) (b : Option UInt8) :
    (run old .failed c d true .provisional b).visible = old ∧
    (run old .failed c d true .provisional b).renamed = none := by
  simp [run, commit]
  split <;> simp

-- Even a genuine positive receipt and a privately linked executable cannot
-- authorize publication after a changed link input, source or destination.
theorem failed_revalidation_discard (old : Output) (image : Bytes) (c : Checks) (d : Delays)
    (stale : c.inputs = false ∨ c.snapshot = false ∨ c.destination = false) :
    run old (.linked image) c d true .provisional (some 0) = ⟨old, true, false, none⟩ := by
  rcases stale with h | h | h <;> simp [run, commit, valid, h]

-- A serial request links only after the final helper verdict. Compare
-- destination bytes, independent of cancellation diagnostics and timings.
def serial (old : Output) (r : Request) (w : Decision) (c : Checks) : Output :=
  if success r then
    match w with
    | .linked image => if valid c then some image else old
    | _ => old
  else old

theorem overlap_sound (old : Output) (r : Request) (w : Decision) (c : Checks) (d : Delays) :
    (run old w c d r.optedIn (frame r) (receipt r)).visible = serial old r w c := by
  by_cases h : ready r = true
  · have opt : r.optedIn = true := by simp [ready] at h; exact h.1.1.1
    cases w <;> cases hs : success r <;> cases hv : valid c <;>
      simp [frame, receipt, h, opt, hs, hv, run, serial, commit]
  · cases w <;> cases hs : success r <;> cases hv : valid c <;>
      simp [frame, h, hs, hv, run, serial, commit]

-- Actual replacement on the provisional path demands both chains of
-- predecessors. The helper can finish before or after the private link.
theorem strict_publication_order (old : Output) (r : Request) (w : Decision)
    (c : Checks) (d : Delays) (t : Nat) (early : frame r = .provisional)
    (renamed : (run old w c d r.optedIn (frame r) (receipt r)).renamed = some t) :
    success r ∧ c.inputs ∧ c.snapshot ∧ c.destination ∧
    Delays.notice < d.published ∧ d.published < d.exited ∧ d.exited < d.accepted ∧
    d.accepted < d.confirmed ∧ d.confirmed < d.drained ∧
    Delays.notice < d.staged ∧ d.staged < d.linked ∧ d.linked < d.drained ∧
    d.drained < d.checked ∧ d.checked < t := by
  have opt := (provisional_requires_ready r).mp early |>.1
  rw [early, opt] at renamed
  have pos : receipt r = some 0 := by
    by_cases bad : receipt r = some 0
    · exact bad
    rw [unconfirmed_discard _ _ _ _ _ bad] at renamed
    contradiction
  have ok := ((receipt_mode r).2.mp pos).2
  cases w <;> simp [run, pos, commit] at renamed
  split at renamed
  · rename_i checks
    simp [valid] at checks
    simp only [Option.some.injEq] at renamed
    refine ⟨ok, checks.1.1, checks.1.2, checks.2, ?_⟩
    simp only [Delays.replaced, Delays.checked, Delays.drained, Delays.linked,
      Delays.staged, Delays.confirmed, Delays.accepted, Delays.exited, Delays.published] at *
    omega
  · contradiction

-- A private link can finish while cache publication is still pending. If
-- the helper subsequently fails, eagerly replacing would expose new bytes.
theorem eager_counterexample :
    let r : Request := ⟨true, true, true, true, false⟩
    let d : Delays := ⟨8, 0, 0⟩
    let c : Checks := ⟨true, true, true⟩
    let old : Output := some [1]
    let w := Decision.linked [2]
    d.linked < d.published ∧ frame r = .provisional ∧ receipt r = some 1 ∧
    (run old w c d true (frame r) (receipt r)).visible = old ∧
    (commit old w c true d.linked).visible ≠ serial old r w c := by decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``provisional_requires_ready, ``receipt_mode, ``read_exactly_when_staged,
    ``unrequested_rejected, ``unconfirmed_discard, ``link_failure_discard,
    ``failed_revalidation_discard, ``overlap_sound,
    ``strict_publication_order, ``eager_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveOverlap: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LiveOverlap
