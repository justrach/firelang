import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.ProofPrefix

-- Model the accepted SMT byte streams in live/proof_prefix.h. The scanner
-- recognizes maximal symbols. Its two classifiers stand for symbol() and
-- generated(). Pinning is fixed by the preceding commands. We assume stable
-- name IDs, faithful cursor storage, and encodable IDs and queue indexes.
abbrev Bytes := List UInt8

structure Context where
  symbol : UInt8 → Bool
  generated : Bytes → Option Nat
  pinned : Nat → Bool

structure Image where
  bytes : Bytes
  queue : List Nat
  deriving DecidableEq

def little (width value : Nat) : Bytes :=
  (List.range width).map fun i => UInt8.ofNat (value >>> (8 * i))

-- idxOf gives the old index for a repeated name, or the next queue slot.
-- The implementation uses a per-question stamp and a saved index for this.
def emit (c : Context) (s : Image) (token : Bytes) : Image :=
  if token = [] then s else
  match c.generated token with
  | none => {s with bytes := s.bytes ++ token}
  | some id =>
    if c.pinned id then {s with bytes := s.bytes ++ (2 :: little 8 id)}
    else ⟨s.bytes ++ (1 :: little 4 (s.queue.idxOf id)),
          if id ∈ s.queue then s.queue else s.queue ++ [id]⟩

structure Scan where
  out : Image
  pending : Bytes

def step (c : Context) (s : Scan) (ch : UInt8) : Scan :=
  if c.symbol ch then {s with pending := s.pending ++ [ch]} else
  let t := emit c s.out s.pending
  ⟨{t with bytes := t.bytes ++ [ch]}, []⟩

def run (c : Context) (s : Image) (raw : Bytes) : Image :=
  let t := raw.foldl (step c) ⟨s, []⟩
  emit c t.out t.pending

def empty : Image := ⟨[], []⟩

-- A cursor can end at any delimiter. A bare symbol at end of input
-- cannot be reused because another byte could extend that symbol.
def boundary (c : Context) (raw : Bytes) : Prop :=
  raw = [] ∨ ∃ xs ch, raw = xs ++ [ch] ∧ c.symbol ch = false

theorem split_sound (c : Context) (s : Image) (left right : Bytes)
    (ok : boundary c left) :
    run c s (left ++ right) = run c (run c s left) right := by
  have clear : (left.foldl (step c) ⟨s, []⟩).pending = [] := by
    rcases ok with rfl | ⟨xs, ch, rfl, delim⟩
    · rfl
    · simp [List.foldl_append, step, delim]
  unfold run
  rw [List.foldl_append]
  generalize left.foldl (step c) ⟨s, []⟩ = mid at clear ⊢
  obtain ⟨out, pending⟩ := mid
  change pending = [] at clear
  subst pending
  rfl

-- A saved cursor consists only of lengths. Finishing the old query and
-- walking its dependencies must leave both parts of the prefix intact.
def extendsImage (a b : Image) : Prop := a.bytes <+: b.bytes ∧ a.queue <+: b.queue

private theorem extendsImage.refl (s : Image) : extendsImage s s :=
  ⟨⟨[], by simp⟩, ⟨[], by simp⟩⟩

private theorem extendsImage.trans {a b d : Image}
    (ab : extendsImage a b) (bd : extendsImage b d) : extendsImage a d :=
  ⟨ab.1.trans bd.1, ab.2.trans bd.2⟩

private theorem emit_grows (c : Context) (s : Image) (token : Bytes) :
    extendsImage s (emit c s token) := by
  unfold emit
  split
  · exact .refl s
  split
  · exact ⟨List.prefix_append .., ⟨[], by simp⟩⟩
  split
  · exact ⟨List.prefix_append .., ⟨[], by simp⟩⟩
  · refine ⟨List.prefix_append .., ?_⟩
    dsimp
    split
    · exact ⟨[], by simp⟩
    · exact List.prefix_append ..

private theorem scan_grows (c : Context) (s : Scan) (raw : Bytes) :
    extendsImage s.out (raw.foldl (step c) s).out := by
  induction raw generalizing s with
  | nil => exact .refl _
  | cons x xs ih =>
    refine extendsImage.trans ?_ (ih (step c s x))
    unfold step
    split
    · exact .refl _
    · exact (emit_grows c s.out s.pending).trans ⟨List.prefix_append .., ⟨[], by simp⟩⟩

theorem run_grows (c : Context) (s : Image) (raw : Bytes) :
    extendsImage s (run c s raw) :=
  (scan_grows c ⟨s, []⟩ raw).trans (emit_grows c _ _)

def restore (completed : Image) (bytes assigned : Nat) : Image :=
  ⟨completed.bytes.take bytes, completed.queue.take assigned⟩

private theorem take_prefix {α : Type} {a b : List α} (h : a <+: b) :
    b.take a.length = a := by
  obtain ⟨tail, rfl⟩ := h
  simp

-- The new suffix may differ arbitrarily. Continuation rebuilds the header
-- (including logic and budget), walks current dependencies and hashes them.
-- Its input image and first-use order agree for every such continuation.
theorem replay_sound {α : Type} (finish : Image → α)
    (old now : Context) (saved current past suffix : Bytes) (completed : Image)
    (unchanged : now = old) (matched : current = saved)
    (ok : boundary old saved)
    (deps : extendsImage (run old empty (saved ++ past)) completed) :
    let mark := run old empty saved
    finish (run now (restore completed mark.bytes.length mark.queue.length) suffix) =
      finish (run now empty (current ++ suffix)) := by
  subst now current
  rw [split_sound old empty saved past ok] at deps
  have keep := (run_grows old (run old empty saved) past).trans deps
  simp [split_sound old empty saved suffix ok, restore, take_prefix keep.1, take_prefix keep.2]

-- v1 and v10 are distinct generated names. Reusing v1 before seeing the
-- final digit would number v1 and emit a spurious literal zero.
private def exampleContext (pin : Bool) : Context :=
  ⟨fun ch => ch != 32,
   fun t => if t = [118,49] then some 1 else if t = [118,49,48] then some 10 else none,
   fun _ => pin⟩

theorem partial_symbol_counterexample :
    let c := exampleContext false
    run c (run c empty [118,49]) [48,32] ≠ run c empty [118,49,48,32] := by
  decide

theorem changed_context_counterexample :
    let a := exampleContext false
    let b := exampleContext true
    boundary a [118,49,32] ∧
      run b (run a empty [118,49,32]) [] ≠ run b empty [118,49,32] := by
  refine ⟨Or.inr ⟨[118,49], 32, rfl, rfl⟩, ?_⟩
  decide

run_cmd do
  for name in [``split_sound, ``extendsImage.refl, ``extendsImage.trans, ``emit_grows,
               ``scan_grows, ``run_grows, ``take_prefix, ``replay_sound,
               ``partial_symbol_counterexample, ``changed_context_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.ProofPrefix
