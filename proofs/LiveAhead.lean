import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Opt-in native prelink after typing. Treat every predicted object as
-- arbitrary bytes, even on a request which later fails checking. Only
-- ordinary compilation can produce a checked object and proof/cache effects.
-- The private child has no channels into that computation. We assume faithful
-- isolation, snapshots and IPC, deterministic links, and atomic replacement
-- from the private directory. This models the protocol, not fork, Mach-O
-- parsing, the platform linker or the filesystem implementation.
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveAhead

abbrev Bytes := List UInt8
abbrev Inputs := Bytes
abbrev Link := Inputs → Bytes → Option Bytes

-- Inputs include all tool, runtime, SDK and dependency identities.
-- Supported objects pass runtime selection and binding validation.
structure Plan where
  inputs : Inputs
  calibrated : Bool
  supported : Bytes → Bool
  compact : Bytes → Option Bytes

-- Contract of the existing compact link path, only on successful supported
-- links. Calibration on a single sample cannot itself establish this law.
def Faithful (p : Plan) (normal : Link) : Prop :=
  ∀ obj image, p.calibrated → p.supported obj →
    p.compact obj = some image → normal p.inputs obj = some image

-- The status-3 frame is optional. Only the calibrated command can run on
-- this path. No missing or rejected prediction triggers a speculative fallback.
def preview (p : Plan) (before : Inputs) (guess : Bytes) : Option Bytes :=
  if p.calibrated && p.supported guess && p.inputs == before then p.compact guess
  else none

structure Prediction where
  guess : Bytes
  before : Inputs
  objectUnchanged : Bool
  stampMatches : Bool
  readback : Bytes

-- readback is independent of the image saved by preview. No inference of
-- byte equality from equal stamps, lengths, symbol lists or hashes.
def promote (p : Plan) (now : Inputs) (checked : Bytes) (g : Prediction) : Option Bytes :=
  if g.guess = checked ∧ p.inputs = now ∧ g.objectUnchanged ∧ g.stampMatches ∧
      preview p g.before g.guess = some g.readback then some g.readback
  else none

theorem calibrated_only (p : Plan) (before : Inputs) (obj image : Bytes)
    (linked : preview p before obj = some image) :
    p.calibrated ∧ p.supported obj ∧ p.inputs = before ∧ p.compact obj = some image := by
  unfold preview at linked
  split at linked
  · rename_i guards
    simp at guards
    exact ⟨guards.1.1, guards.1.2, guards.2, linked⟩
  · contradiction

theorem rejected_prediction (p : Plan) (now : Inputs) (obj : Bytes) (g : Prediction)
    (bad : g.guess ≠ obj ∨ p.inputs ≠ now ∨ g.objectUnchanged = false ∨
      g.stampMatches = false ∨ preview p g.before g.guess ≠ some g.readback) :
    promote p now obj g = none := by
  unfold promote
  split
  · rename_i h
    obtain ⟨a, b, c, d, e⟩ := h
    rw [a] at e
    exact False.elim (by simp [a, b, c, d, e] at bad)
  · rfl

theorem promotion_sound (p : Plan) (normal : Link) (faithful : Faithful p normal)
    (now : Inputs) (obj image : Bytes) (g : Prediction)
    (hit : promote p now obj g = some image) :
    normal now obj = some image := by
  unfold promote at hit
  split at hit
  · rename_i h
    obtain ⟨same, current, _, _, saved⟩ := h
    obtain ⟨cal, supported, _, linked⟩ := calibrated_only _ _ _ _ saved
    rw [← current, ← same, ← Option.some.inj hit]
    exact faithful _ _ cal supported linked
  · contradiction

-- A rejected attempt falls back to normal linking on the checked object.
def select (p : Plan) (normal : Link) (g : Option Prediction) : Link :=
  fun now obj =>
    match g.bind (promote p now obj) with
    | some image => some image
    | none => normal now obj

theorem selection_sound (p : Plan) (normal : Link) (faithful : Faithful p normal)
    (g : Option Prediction) (now : Inputs) (obj : Bytes) :
    select p normal g now obj = normal now obj := by
  cases g with
  | none => rfl
  | some guess =>
    simp only [select, Option.bind_some]
    split
    · rename_i image h
      exact (promotion_sound p normal faithful now obj image guess h).symm
    · rfl

-- checked is absent on a failed compiler response. confirmed stands for a
-- successful final frame or a positive receipt on a provisional frame.
-- Effects are opaque, including any writes on unsuccessful requests.
structure Authority where
  checked : Option Bytes
  confirmed : Bool
  effects : Bytes

structure Guards where
  inputsCurrent : Bool
  sourceCurrent : Bool
  destinationOK : Bool
  renameOK : Bool

structure Result where
  visible : Option Bytes
  built : Bool
  effects : Bytes
  deriving DecidableEq

def discard (old : Option Bytes) (a : Authority) : Result :=
  ⟨old, false, a.effects⟩

-- Neither private staging nor moving a candidate inside the temporary
-- directory publishes anything. The public transition is an atomic rename.
def finish (old : Option Bytes) (a : Authority) (v : Guards) (stage : Option Bytes) : Result :=
  if a.confirmed && v.inputsCurrent && v.sourceCurrent && v.destinationOK && v.renameOK then
    match stage with
    | some image => ⟨some image, true, a.effects⟩
    | none => discard old a
  else discard old a

def ahead (p : Plan) (normal : Link) (g : Option Prediction) (now : Inputs)
    (old : Option Bytes) (a : Authority) (v : Guards) : Result :=
  finish old a v (a.checked.bind (select p normal g now))

-- The serial procedure waits for confirmation before linking.
def serial (normal : Link) (now : Inputs) (old : Option Bytes) (a : Authority)
    (v : Guards) : Result :=
  if a.confirmed then finish old a v (a.checked.bind (normal now)) else discard old a

theorem ahead_sound (p : Plan) (normal : Link) (faithful : Faithful p normal)
    (g : Option Prediction) (now : Inputs) (old : Option Bytes) (a : Authority) (v : Guards) :
    ahead p normal g now old a v = serial normal now old a v := by
  have eq : select p normal g now = normal now := funext (selection_sound p normal faithful g now)
  unfold ahead serial
  rw [eq]
  cases h : a.confirmed <;> simp [finish, h]

theorem prediction_isolated (p : Plan) (normal : Link) (g : Option Prediction)
    (now : Inputs) (old : Option Bytes) (a : Authority) (v : Guards) :
    (ahead p normal g now old a v).effects = a.effects := by
  unfold ahead finish
  split
  · split <;> rfl
  · rfl

-- Failure preservation needs no linker law, even with an arbitrary prediction.
theorem failed_build_preserves (p : Plan) (normal : Link) (g : Option Prediction)
    (now : Inputs) (old : Option Bytes) (a : Authority) (v : Guards)
    (bad : a.checked = none ∨ a.confirmed = false ∨ v.inputsCurrent = false ∨
      v.sourceCurrent = false ∨ v.destinationOK = false ∨ v.renameOK = false) :
    ahead p normal g now old a v = discard old a := by
  rcases bad with h | h | h | h | h | h <;> simp [ahead, finish, h]

-- A published image has an ordinary successful link witness on the
-- authoritative bytes, even when a prediction was available first.
theorem published_checked (p : Plan) (normal : Link) (faithful : Faithful p normal)
    (g : Option Prediction) (now : Inputs) (old : Option Bytes) (a : Authority) (v : Guards)
    (built : (ahead p normal g now old a v).built) :
    ∃ obj image, a.checked = some obj ∧ normal now obj = some image ∧
      (ahead p normal g now old a v).visible = some image ∧
      a.confirmed ∧ v.inputsCurrent ∧ v.sourceCurrent ∧ v.destinationOK ∧ v.renameOK := by
  have eq : select p normal g now = normal now := funext (selection_sound p normal faithful g now)
  unfold ahead finish at built ⊢
  rw [eq] at built ⊢
  split at built
  · rename_i ok
    rw [ite_eq_left ok]
    simp at ok
    cases h : a.checked with
    | none => simp [h, discard] at built
    | some obj =>
      cases link : normal now obj with
      | none => simp [h, link, discard] at built
      | some image =>
        refine ⟨obj, image, rfl, link, ?_, ok.1.1.1.1, ok.1.1.1.2, ok.1.1.2, ok.1.2, ok.2⟩
        simp [link]
  · contradiction

def join : Link := fun inputs obj => some (obj ++ inputs)
def sample : Plan := ⟨[9], true, fun _ => true, join [9]⟩
def wrong : Prediction := ⟨[2], [9], true, true, [2, 9]⟩
def tampered : Prediction := {wrong with readback := [3, 9]}

-- All objects here have matching length and supported bindings.
theorem missing_object_check_counterexample :
    preview sample [9] wrong.guess = some wrong.readback ∧
    some wrong.readback ≠ join [9] [1] ∧
    select sample join (some wrong) [9] [1] = join [9] [1] := by decide

theorem missing_image_check_counterexample :
    tampered.stampMatches ∧ tampered.guess = [2] ∧
    some tampered.readback ≠ join [9] [2] ∧
    promote sample [9] [2] tampered = none := by decide

theorem stale_plan_counterexample :
    promote sample [9] [2] wrong = some wrong.readback ∧
    some wrong.readback ≠ join [8] [2] ∧
    promote sample [8] [2] wrong = none := by decide

theorem missing_confirmation_counterexample :
    let a : Authority := ⟨some [2], false, []⟩
    let v : Guards := ⟨true, true, true, true⟩
    let old : Option Bytes := some [0]
    promote sample [9] [2] wrong = some wrong.readback ∧
    (ahead sample join (some wrong) [9] old a v).visible = old ∧
    some wrong.readback ≠ (serial join [9] old a v).visible := by decide

run_cmd do
  let thms := [``calibrated_only, ``rejected_prediction, ``promotion_sound, ``selection_sound,
    ``ahead_sound, ``prediction_isolated, ``failed_build_preserves, ``published_checked,
    ``missing_object_check_counterexample,
    ``missing_image_check_counterexample, ``stale_plan_counterexample, ``missing_confirmation_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveAhead: audited {thms.length} theorems"

end Fire.LiveAhead
