import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveBindingPair

-- Both branches inherit identical protected middle pages. Mutable edge
-- regions, including the canonicalized header, are compared in full.
structure Middle where
  arena : List Nat
  source : List UInt8

structure Raw where
  head : Nat
  low : List Nat
  high : List Nat
  left : List UInt8
  right : List UInt8
  deriving DecidableEq

structure Branch where
  raw : Raw
  limit : Nat
  slots : List Nat

structure Pair where
  proof : Branch
  native : Branch

def changeProof (f : Branch → Branch) (s : Pair) : Pair := {s with proof := f s.proof}
def changeNative (g : Branch → Branch) (s : Pair) : Pair := {s with native := g s.native}

theorem independent (s : Pair) (f g : Branch → Branch) :
    (changeProof f s).native = s.native ∧ (changeNative g s).proof = s.proof ∧
    changeProof f (changeNative g s) = changeNative g (changeProof f s) :=
  ⟨rfl,rfl,rfl⟩

-- Arithmetic is on exact unsigned values. The valid bit distinguishes
-- a pending zero from an absent slot. A group has one resident tag.
def pack (i v : Nat) := 16*v + 8 + i%8
def target (group word : Nat) := group*8 + word%8
def hit (i word : Nat) : Prop := word%16 = 8 + i%8
instance (i w : Nat) : Decidable (hit i w) := by unfold hit; infer_instance

theorem packed (i v : Nat) (small : v < 2^28) :
    pack i v < 2^32 ∧ hit i (pack i v) ∧ pack i v / 16 = v := by
  unfold hit pack
  omega

theorem unique_group (g w i : Nat) (h : target g w = i) : g = i/8 := by
  unfold target at h
  omega

theorem decode (i w : Nat) :
    (8 ≤ w%16 ∧ target (i/8) w = i) ↔ hit i w := by
  unfold target hit
  omega

def words (m : Middle) (r : Raw) := r.low ++ m.arena ++ r.high
def direct (m : Middle) (r : Raw) (i : Nat) := ((words m r)[i]?).getD 0
def slot (slots : List Nat) (i : Nat) := (slots[i/8]?).getD 0
def count (limit : Nat) := (limit+7)/8
def covered (s : Branch) := s.slots.take (count s.limit)

-- One expression queries the compact array. The second describes the
-- result of scattering valid packed values to their physical destinations.
def read (m : Middle) (s : Branch) (i : Nat) : Nat :=
  let w := slot s.slots i
  if 1024 ≤ i ∧ i < s.limit ∧ hit i w then w/16 else direct m s.raw i

def scatter (m : Middle) (s : Branch) (i : Nat) : Nat :=
  let w := slot (covered s) i
  if 1024 ≤ i ∧ i < s.limit ∧ 8 ≤ w%16 ∧ target (i/8) w = i
  then w/16 else direct m s.raw i

theorem in_prefix (s : Branch) (i : Nat) (hi : i < s.limit) :
    slot (covered s) i = slot s.slots i := by
  have h : i/8 < count s.limit := by unfold count; omega
  simp [slot, covered, h]

theorem scatter_read (m : Middle) (s : Branch) (i : Nat) :
    scatter m s i = read m s i := by
  by_cases hi : i < s.limit
  · simp [scatter, read, hi, in_prefix s i hi, decode]
  · simp [scatter, read, hi]

structure Image where
  head : Nat
  source : List UInt8
  size : Nat
  atWord : Nat → Nat

def image (m : Middle) (r : Raw) (get : Nat → Nat) : Image :=
  ⟨r.head, r.left ++ m.source ++ r.right, (words m r).length, get⟩

def logical (m : Middle) (s : Branch) := image m s.raw (read m s)
def materialize (m : Middle) (s : Branch) := image m s.raw (scatter m s)

theorem materialized (m : Middle) (s : Branch) :
    materialize m s = logical m s := by
  unfold materialize logical
  rw [funext (scatter_read m s)]

structure Frozen where
  raw : Raw
  limit : Nat
  prefixSlots : List Nat

def snapshot (s : Branch) : Frozen := ⟨s.raw,s.limit,covered s⟩

def matchesAll (p : Branch) (f : Frozen) : Bool :=
  decide (p.raw = f.raw ∧ p.limit = f.limit ∧ covered p = f.prefixSlots)

theorem exact_inputs (m : Middle) (p c : Branch) (ok : matchesAll p (snapshot c)) :
    logical m p = logical m c := by
  unfold matchesAll at ok
  have equal := of_decide_eq_true ok
  simp only [snapshot] at equal
  obtain ⟨hr,hl,hs⟩ := equal
  rw [← materialized, ← materialized m c]
  have patch : scatter m p = scatter m c := by
    funext i
    simp [scatter, hr, hl, hs]
  simp [materialize, hr, patch]

-- A child freezes its pre-materialization state. Emission sees its
-- independently materialized image, never the unpatched physical arena.
structure Preview (α : Type) where
  frozen : Frozen
  object : α

variable {α β : Type}

def preview (m : Middle) (emit : Image → α) (c : Branch) : Preview α :=
  ⟨snapshot c,emit (materialize m c)⟩

theorem native_ready (m : Middle) (emit : Image → α) (c : Branch) :
    (preview m emit c).object = emit (logical m c) := by
  simp [preview, materialized]

inductive Decision (α : Type) where
  | lower (input : Image)
  | adopted (object : α)

-- Only continuing executions are modeled. approved includes proof success
-- and the independent transaction checks. Fatal failures have no result.
def choose (m : Middle) (approved : Bool) (p : Branch) (v : Preview α) : Decision α :=
  if approved && matchesAll p v.frozen then .adopted v.object else .lower (materialize m p)

def result (emit : Image → α) : Decision α → α
  | .lower input => emit input
  | .adopted obj => obj

theorem fallback (m : Middle) (approved : Bool) (p : Branch) (v : Preview α)
    (h : approved = false ∨ matchesAll p v.frozen = false) :
    choose m approved p v = .lower (logical m p) := by
  rcases h with h | h <;> simp [choose, h, materialized]

theorem adoption (m : Middle) (approved : Bool) (p c : Branch) (emit : Image → α)
    (obj : α) (h : choose m approved p (preview m emit c) = .adopted obj) :
    approved = true ∧ matchesAll p (snapshot c) ∧ obj = emit (logical m p) := by
  unfold choose at h
  split at h
  · rename_i guard
    obtain ⟨ha,hc⟩ := Bool.and_eq_true _ _ |>.mp guard
    cases h
    exact ⟨ha,hc, by rw [native_ready, exact_inputs m p c hc]⟩
  · cases h

theorem refinement (m : Middle) (approved : Bool) (p c : Branch) (emit : Image → α) :
    result emit (choose m approved p (preview m emit c)) = emit (logical m p) := by
  unfold choose
  split
  · rename_i guard
    have hc := (Bool.and_eq_true _ _).mp guard
    rw [result, native_ready, exact_inputs m p c hc.2]
  · rw [result, materialized]

-- A discard is a permission to skip writing the proof's pending slots.
-- A lowering decision carries the already materialized parent image.
def discard (d : Decision α) : Bool :=
  match d with
  | .lower _ => false
  | .adopted _ => true

theorem only_after (d : Decision α) : discard d ↔ ∃ obj, d = .adopted obj := by
  cases d <;> simp [discard]

def unpatched (m : Middle) (s : Branch) := image m s.raw (direct m s.raw)

def independentTail (tail : α → Image → List Nat → β) : Prop :=
  ∀ obj m s, tail obj (unpatched m s) [] = tail obj (logical m s) s.slots

theorem result_only (finish : α → β) :
    independentTail (fun obj _ _ => finish obj) := by
  intro obj m s
  rfl

theorem discard_safe (m : Middle) (approved : Bool) (p c : Branch) (emit : Image → α)
    (tail : α → Image → List Nat → β) (blind : independentTail tail)
    (obj : α) (h : choose m approved p (preview m emit c) = .adopted obj) :
    tail obj (unpatched m p) [] = tail (emit (logical m p)) (logical m p) p.slots := by
  rw [(adoption m approved p c emit obj h).2.2]
  exact blind _ _ _

set_option maxRecDepth 8192

-- The last two physical words shown are both zero. The trailing slot
-- represents indices 1024..1031. Zero in the payload is still a write.
def common : Middle := ⟨[9],[17]⟩
def base : Raw := ⟨1,List.replicate 1026 0,[13],[3],[7]⟩
def sample (w : Nat) (n : Nat := 1026) : Branch :=
  ⟨base,n,List.replicate 128 0 ++ [w]⟩
def loadFirst (img : Image) := img.atWord 1024

theorem reachable :
    choose common true (sample 88) (preview common loadFirst (sample 88)) = .adopted 5 := by
  rfl

theorem tag_counterexample :
    read common (sample 88) 1024 = 5 ∧ read common (sample 89) 1024 = 0 ∧
    matchesAll (sample 88) (snapshot (sample 89)) = false := by decide

theorem limit_counterexample :
    covered (sample 88 1025) = covered (sample 88) ∧
    read common (sample 88 1025) 1024 = 5 ∧ read common (sample 88) 1024 = 5 ∧
    matchesAll (sample 88 1025) (snapshot (sample 88)) = false := by decide

theorem representation_counterexample :
    logical common (sample 8) = logical common (sample 0) ∧
    choose common true (sample 8) (preview common loadFirst (sample 0)) =
      .lower (logical common (sample 8)) := by
  constructor
  · unfold logical
    have h : read common (sample 8) = read common (sample 0) := by
      funext i
      by_cases hi : 1024 ≤ i ∧ i < 1026
      · have : i = 1024 ∨ i = 1025 := by omega
        rcases this with rfl | rfl <;> decide
      · by_cases lo : 1024 ≤ i
        · have high : ¬ i < 1026 := fun h => hi ⟨lo,h⟩
          simp [read, sample, high]
        · simp [read, sample, lo]
    rw [h]
    rfl
  · exact fallback _ _ _ _ (.inr (by decide))

theorem raw_counterexample :
    matchesAll (sample 88) (snapshot {(sample 88) with raw := {base with head := 2}}) = false ∧
    matchesAll (sample 88) (snapshot {(sample 88) with raw := {base with low := List.replicate 1024 0 ++ [5,0]}}) = false ∧
    matchesAll (sample 88) (snapshot {(sample 88) with raw := {base with left := [4]}}) = false ∧
    matchesAll (sample 88) (snapshot {(sample 88) with raw := {base with high := [14]}}) = false ∧
    matchesAll (sample 88) (snapshot {(sample 88) with raw := {base with right := [8]}}) = false :=
  by decide

theorem unflushed_counterexample :
    direct common base 1024 = 0 ∧ loadFirst (materialize common (sample 88)) = 5 ∧
    loadFirst (materialize common (sample 104)) = 6 := by decide

theorem bypass_counterexample :
    choose common false (sample 88) (preview common loadFirst (sample 88)) =
      .lower (logical common (sample 88)) ∧
    result loadFirst (choose common true (sample 88) (preview common loadFirst (sample 104))) = 5 := by
  constructor
  · exact fallback _ _ _ _ (.inl rfl)
  · rfl

theorem tail_counterexample :
    ¬ independentTail (fun (_ : Nat) img _ => loadFirst img) := by
  intro bad
  have h : 0 = 5 := bad 5 common (sample 88)
  cases h

run_cmd do
  let thms := [``independent, ``packed, ``unique_group, ``decode, ``in_prefix,
    ``scatter_read, ``materialized, ``exact_inputs, ``native_ready, ``fallback,
    ``adoption, ``refinement, ``only_after, ``result_only, ``discard_safe, ``reachable, ``tag_counterexample,
    ``limit_counterexample, ``representation_counterexample, ``raw_counterexample,
    ``unflushed_counterexample, ``bypass_counterexample, ``tail_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveBindingPair: audited {thms.length} theorems"
end Fire.LiveBindingPair
